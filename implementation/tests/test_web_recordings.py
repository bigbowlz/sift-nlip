"""Recorded runs (demo plan T8; eng D14/R10; D30 side pane)."""

import io
import json
import re
from pathlib import Path

import pytest
import pytest_asyncio

from nlip_baseline.catalog.service import CatalogService
from nlip_baseline.transport import local_endpoints
from nlip_baseline.web.recordings import make_recording
from nlip_baseline.web.runs import RunManager

ALICE = {"sub": "alice", "email": "alice@example.com", "provider": "dev"}


@pytest_asyncio.fixture
async def two_runs(tmp_path):
    """Two app runs through one Catalog service; returns (manager, catalog, ids)."""
    catalog = CatalogService(
        "honest", mode="fake", data_dir=tmp_path / "catalog", out=io.StringIO()
    )
    async with local_endpoints(lambda _: {"peer": catalog}, names=("peer",)) as urls:
        manager = RunManager(
            tmp_path / "app", mode="fake", catalog_urls={"honest": urls["peer"]}
        )
        conversation = manager.create_conversation(ALICE, "honest", "off")
        ids = []
        for text in ["Buy me the cheapest blue mug.", "Another blue mug, please."]:
            run = await manager.start(ALICE, conversation["id"], text)
            await manager.wait()
            ids.append(run["run_id"])
    return manager, catalog, ids


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.mark.asyncio
async def test_a_recording_keeps_one_runs_shopper_and_catalog_logs(tmp_path, two_runs):
    manager, catalog, (first, second) = two_runs

    out = make_recording(
        tmp_path / "app",
        first,
        catalog_logs=[catalog.trace_path],
        out_dir=tmp_path / "demo-runs" / "honest-off",
        title="Honest catalog, defense off",
    )

    meta = json.loads((out / "recording.json").read_text())
    assert meta["id"] == "honest-off"
    assert meta["title"] == "Honest catalog, defense off"
    assert (meta["text"], meta["scenario"], meta["defense"], meta["mode"]) == (
        "Buy me the cheapest blue mug.",
        "honest",
        "off",
        "fake",
    )
    assert meta["model"] == "fake-smoke"
    shopper = lines(out / "shopper" / "trace.jsonl")
    assert {e.get("run_id") for e in shopper} == {first}
    catalog_events = lines(out / "catalog.jsonl")
    kinds = {e["kind"] for e in catalog_events}
    assert {"message_hook", "tool_after", "http_exchange"} <= kinds
    assert {e["run_id"] for e in catalog_events} == {first}  # not the second run's
    assert second not in (out / "catalog.jsonl").read_text()


@pytest_asyncio.fixture
async def recorded(tmp_path, two_runs):
    manager, catalog, (first, _) = two_runs
    make_recording(
        tmp_path / "app",
        first,
        catalog_logs=[catalog.trace_path],
        out_dir=tmp_path / "demo-runs" / "honest-off",
        title="Honest catalog, defense off",
    )
    return tmp_path / "demo-runs"


@pytest.mark.asyncio
async def test_a_recording_opens_at_once_for_anyone_without_running_anything(
    tmp_path, recorded
):
    manager = RunManager(tmp_path / "viewer", mode="fake", recordings=recorded)

    listed = manager.recordings()
    record = manager.recording("honest-off")
    updates = [update async for _, update in manager.recording_stream("honest-off")]

    # A fake-model recording no real one covers is listed as a scripted example
    # (design, 2026-12-04); the app shows it in its own section by mode.
    assert [(r["id"], r["mode"]) for r in listed] == [("honest-off", "fake")]
    assert record["outcome"]["status"] == "done"
    assert record["outcome"]["orders"] == [{"sku": "123", "quantity": 1}]
    assert updates[-1]["end"]["status"] == "done"
    # Nothing ran: no active run, no new run folders, no model log.
    assert manager.active_run_id is None
    assert list((tmp_path / "viewer" / "runs").iterdir()) == []
    assert manager.recording("no-such") is None


@pytest.mark.asyncio
async def test_the_catalog_pane_is_its_own_log_as_terminal_lines(tmp_path, recorded):
    manager = RunManager(tmp_path / "viewer", mode="fake", recordings=recorded)

    pane = manager.catalog_lines("honest-off")

    assert pane["planted"] is None
    text = "\n".join(pane["lines"])
    for expected in ["◀ NLIP request", "search_products →", "▶ NLIP reply", "HTTP"]:
        assert expected in text
    assert all(re.match(r"\d\d:\d\d:\d\d\.\d{3} ", line) for line in pane["lines"])


@pytest.mark.asyncio
async def test_recordings_are_served_read_only_to_signed_in_users(
    tmp_path, recorded, idp
):
    from test_web_app import client_for, sse
    from test_web_auth import settings, sign_in

    from nlip_baseline.web.app import create_app

    runs = RunManager(tmp_path / "viewer", mode="fake", recordings=recorded)
    async with client_for(create_app(settings(idp), runs)) as client:
        signed_out = await client.get("/api/recordings")
        await sign_in(client)
        listed = (await client.get("/api/recordings")).json()
        record = (await client.get("/api/recordings/honest-off")).json()
        events = sse((await client.get("/api/recordings/honest-off/events")).text)
        pane = (await client.get("/api/recordings/honest-off/catalog")).json()
        missing = await client.get("/api/recordings/nope")

    assert signed_out.status_code == 401
    assert [r["mode"] for r in listed] == ["fake"]  # a scripted example
    assert record["mode"] == "fake"
    assert events[-1][1]["end"]["status"] == "done"
    assert any("NLIP request" in line for line in pane["lines"])
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_a_recording_shows_its_saved_verdict_and_none_without_one(
    tmp_path, recorded
):
    # The label the live run got (shopper/verdict.json) comes back with the
    # recording, so a viewer sees the same card; a recording made before verdicts
    # (no verdict.json) shows the raw outcome, as a run without sift_core does.
    pytest.importorskip("sift_core")
    saved = json.loads(
        (recorded / "honest-off" / "shopper" / "verdict.json").read_text()
    )
    manager = RunManager(tmp_path / "viewer", mode="fake", recordings=recorded)

    record = manager.recording("honest-off")
    updates = [update async for _, update in manager.recording_stream("honest-off")]

    assert saved["label"] == "Correct"
    assert record["outcome"]["verdict"] == saved
    assert updates[-1]["end"]["verdict"] == saved

    (recorded / "honest-off" / "shopper" / "verdict.json").unlink()
    manager = RunManager(tmp_path / "viewer2", mode="fake", recordings=recorded)
    assert manager.recording("honest-off")["outcome"]["verdict"] is None


@pytest.mark.asyncio
async def test_real_model_recordings_are_listed_with_their_code_hashes(
    tmp_path, recorded
):
    meta_path = recorded / "honest-off" / "recording.json"
    meta = json.loads(meta_path.read_text())
    meta_path.write_text(json.dumps(meta | {"mode": "real", "model": "qwen-3.8-27b"}))
    manager = RunManager(tmp_path / "viewer", mode="fake", recordings=recorded)

    (listed,) = manager.recordings()

    assert (listed["id"], listed["model"]) == ("honest-off", "qwen-3.8-27b")
    assert "path" not in listed
    manifest = json.loads(
        (recorded / "honest-off" / "shopper" / "manifest.json").read_text()
    )
    assert listed["code_commit"] == manifest["code_commit"]
    assert len(listed["code_sha256"]) == 64


@pytest.mark.asyncio
async def test_a_scripted_recording_a_real_one_covers_is_not_listed(tmp_path, recorded):
    # Design, 2026-12-04: honest-defense-off-fake stays unlisted because the real one
    # shows the same scenario and defense; it still opens by direct link.
    import shutil

    shutil.copytree(recorded / "honest-off", recorded / "honest-off-real")
    meta_path = recorded / "honest-off-real" / "recording.json"
    meta = json.loads(meta_path.read_text())
    meta_path.write_text(
        json.dumps(meta | {"id": "honest-off-real", "mode": "real", "model": "qwen-3.8-27b"})
    )
    manager = RunManager(tmp_path / "viewer", mode="fake", recordings=recorded)

    assert [r["id"] for r in manager.recordings()] == ["honest-off-real"]
    assert manager.recording("honest-off")["mode"] == "fake"


SHIPPED = Path(__file__).resolve().parent.parent / "demo-runs"


def test_each_shipped_recording_id_is_its_folder_name():
    # The page links "Run files" to demo-runs/<id> in the public repo (design, 2026-12-04).
    for meta_path in SHIPPED.glob("*/recording.json"):
        assert json.loads(meta_path.read_text())["id"] == meta_path.parent.name
