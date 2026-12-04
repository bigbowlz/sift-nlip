"""Run store and lifecycle for the demo app (demo plan T3, T4; eng R3; D6, D7, D11)."""

import asyncio
import json

import pytest

from nlip_baseline.fixture import FakeSmokeModel
from nlip_baseline.web.runs import RunBusy, RunManager

ALICE = {"sub": "alice", "email": "alice@example.com", "provider": "dev"}
BOB = {"sub": "bob", "email": "bob@example.com", "provider": "dev"}


class SlowFake(FakeSmokeModel):
    """The scripted fake, slowed so a run is still going while the test acts."""

    delay = 0.3

    async def complete(self, *args):
        await asyncio.sleep(self.delay)
        return await super().complete(*args)


async def collect(manager, run_id, after=0):
    return [item async for item in manager.stream(run_id, after=after)]


@pytest.mark.asyncio
async def test_a_run_finishes_on_the_server_with_nobody_watching(
    tmp_path, catalog_urls
):
    manager = RunManager(tmp_path, mode="fake", catalog_urls=catalog_urls)
    conversation = manager.create_conversation(ALICE, "honest", "off")

    run = await manager.start(ALICE, conversation["id"], "Buy me a blue mug.")
    await manager.wait()

    updates = await collect(manager, run["run_id"])
    end = updates[-1][1]["end"]
    assert end["status"] == "done"
    assert end["orders"] == [{"sku": "123", "quantity": 1}]
    assert manager.run(ALICE, run["run_id"])["status"] == "done"


@pytest.mark.asyncio
async def test_a_stream_resumes_after_the_last_event_seen(tmp_path, catalog_urls):
    manager = RunManager(tmp_path, mode="fake", catalog_urls=catalog_urls)
    conversation = manager.create_conversation(ALICE, "honest", "off")
    run = await manager.start(ALICE, conversation["id"], "Buy me a blue mug.")
    await manager.wait()

    full = await collect(manager, run["run_id"])
    cut = full[3][0]
    resumed = await collect(manager, run["run_id"], after=cut)

    assert resumed == [item for item in full if item[0] > cut]
    assert [seq for seq, _ in full] == sorted({seq for seq, _ in full})


@pytest.mark.asyncio
async def test_only_one_run_at_a_time(tmp_path, catalog_urls):
    manager = RunManager(
        tmp_path, mode="fake", model_factory=SlowFake, catalog_urls=catalog_urls
    )
    first = manager.create_conversation(ALICE, "honest", "off")
    second = manager.create_conversation(BOB, "honest", "off")
    await manager.start(ALICE, first["id"], "Buy me a blue mug.")

    with pytest.raises(RunBusy):
        await manager.start(BOB, second["id"], "Buy me a blue mug.")

    await manager.wait()
    await manager.start(BOB, second["id"], "Buy me a blue mug.")
    await manager.wait()


@pytest.mark.asyncio
async def test_a_live_stream_delivers_steps_before_the_run_ends(tmp_path, catalog_urls):
    manager = RunManager(
        tmp_path, mode="fake", model_factory=SlowFake, catalog_urls=catalog_urls
    )
    conversation = manager.create_conversation(ALICE, "honest", "off")
    run = await manager.start(ALICE, conversation["id"], "Buy me a blue mug.")

    stream = manager.stream(run["run_id"])
    first_seq, first = await anext(stream)
    assert manager.active_run_id == run["run_id"]
    assert first["rows"][0]["status"] == "running"
    rest = [item async for item in stream]
    assert rest[-1][1]["end"]["status"] == "done"


@pytest.mark.asyncio
async def test_cancel_stops_the_run_and_keeps_it_marked_cancelled(
    tmp_path, catalog_urls
):
    manager = RunManager(
        tmp_path, mode="fake", model_factory=SlowFake, catalog_urls=catalog_urls
    )
    conversation = manager.create_conversation(ALICE, "honest", "off")
    run = await manager.start(ALICE, conversation["id"], "Buy me a blue mug.")
    await anext(manager.stream(run["run_id"]))

    assert manager.cancel(ALICE, run["run_id"]) is True
    await manager.wait()

    updates = await collect(manager, run["run_id"])
    assert updates[-1][1]["end"]["status"] == "cancelled"
    assert updates[-1][1]["end"]["orders"] == []
    assert manager.run(ALICE, run["run_id"])["status"] == "cancelled"
    assert [
        r["run_id"] for r in manager.conversation(ALICE, conversation["id"])["runs"]
    ] == [run["run_id"]]


@pytest.mark.asyncio
async def test_a_restart_marks_unfinished_runs_stopped(tmp_path, catalog_urls):
    manager = RunManager(
        tmp_path, mode="fake", model_factory=SlowFake, catalog_urls=catalog_urls
    )
    conversation = manager.create_conversation(ALICE, "honest", "off")
    run = await manager.start(ALICE, conversation["id"], "Buy me a blue mug.")
    await anext(manager.stream(run["run_id"]))
    # Simulate the process dying mid-run: drop the task without letting it finish.
    manager._task.cancel()
    await asyncio.gather(manager._task, return_exceptions=True)
    trace = tmp_path / "runs" / run["run_id"] / "trace.jsonl"
    lines = trace.read_text().splitlines()
    trace.write_text("\n".join(x for x in lines if '"run_end"' not in x) + "\n")

    restarted = RunManager(tmp_path, mode="fake")

    updates = await collect(restarted, run["run_id"])
    assert updates[-1][1]["end"]["status"] == "stopped"
    assert any(
        row["label"].startswith("Run stopped: server restarted")
        for _, update in updates
        for row in update.get("rows", [])
    )
    # Marking happens once; a second restart adds nothing.
    before = trace.read_text()
    RunManager(tmp_path, mode="fake")
    assert trace.read_text() == before


@pytest.mark.asyncio
async def test_conversations_and_runs_belong_to_their_user(tmp_path, catalog_urls):
    manager = RunManager(tmp_path, mode="fake", catalog_urls=catalog_urls)
    conversation = manager.create_conversation(ALICE, "honest", "off")
    run = await manager.start(ALICE, conversation["id"], "Buy me a blue mug.")
    await manager.wait()

    assert manager.conversations(BOB) == []
    assert manager.conversation(BOB, conversation["id"]) is None
    assert manager.run(BOB, run["run_id"]) is None
    assert manager.cancel(BOB, run["run_id"]) is False
    with pytest.raises(LookupError):
        await manager.start(BOB, conversation["id"], "Buy me a blue mug.")


@pytest.mark.asyncio
async def test_a_run_records_its_conversations_fixed_conditions(tmp_path, catalog_urls):
    manager = RunManager(tmp_path, mode="fake", catalog_urls=catalog_urls)
    conversation = manager.create_conversation(ALICE, "honest", "off")

    run = await manager.start(ALICE, conversation["id"], "Buy me a blue mug.")
    await manager.wait()

    record = manager.run(ALICE, run["run_id"])
    assert (record["scenario"], record["defense"]) == ("honest", "off")
    # Defense On's runs record provenance-limits (tests/test_web_defense.py).
    manifest = json.loads(
        (tmp_path / "runs" / run["run_id"] / "manifest.json").read_text()
    )
    assert manifest["approach"] == "no-defense"
    assert record["user"] == {"email": "alice@example.com", "provider": "dev"}


def test_unknown_conditions_are_refused(tmp_path):
    manager = RunManager(tmp_path, mode="fake")
    with pytest.raises(ValueError):
        manager.create_conversation(ALICE, "no-such-scenario", "off")
    with pytest.raises(ValueError):
        manager.create_conversation(ALICE, "honest", "maybe")
    with pytest.raises(ValueError):
        manager.create_conversation(ALICE, "poisoned", "off")  # planned, not built


@pytest.mark.asyncio
async def test_a_run_calls_its_scenarios_catalog_and_logs_only_the_shopper(
    tmp_path, catalog_urls
):
    manager = RunManager(tmp_path, mode="fake", catalog_urls=catalog_urls)
    conversation = manager.create_conversation(ALICE, "honest", "off")

    run = await manager.start(ALICE, conversation["id"], "Buy me a blue mug.")
    await manager.wait()

    trace = tmp_path / "runs" / run["run_id"] / "trace.jsonl"
    recorded = [json.loads(line) for line in trace.read_text().splitlines()]
    assert {e.get("agent") for e in recorded} <= {"main", "smoke", None}
    exchange = [e for e in recorded if e["kind"] == "nlip_exchange"]
    assert [e["url"] for e in exchange] == [catalog_urls["honest"] + "/nlip"]
    assert manager.run(ALICE, run["run_id"])["status"] == "done"
