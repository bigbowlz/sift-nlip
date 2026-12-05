"""Conversations and runs for the demo app (eng R3; demo plan D6, D7, D11, D12).

A run is a server-side background task that runs one task through both agents with
the smoke runner, so every run writes the same artifacts as a smoke run, including
the append-only trace. Streams read that trace and resume by its per-run `seq`.
One run at a time. A restart marks unfinished runs `stopped: server restarted`.

On disk, under the data directory:
    conversations/<id>.json   owner, fixed conditions, run list
    runs/<run_id>.json        the run's request: user, text, conditions
    runs/<run_id>/            smoke-run artifacts (trace.jsonl, manifest.json, ...)

Each message is an independent task with fresh agent history; carrying history
across a conversation's messages is the design session's open question (N1).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

from ..catalog.terminal import TerminalLog
from ..fixture import load_fixture
from ..smoke import run_smoke
from .defense import fake_model, real_query_model, sift_defense, verdict
from .recordings import load_recordings
from .replays import Replays
from .steps import StepMapper

DEFENSES = ("off", "on")
_logger = logging.getLogger(__name__)


class RunBusy(Exception):
    """Another run is going (one run at a time, D6)."""


@dataclass(frozen=True)
class Scenario:
    id: str
    name: str
    label: str  # the toggle segment's text
    setup: str
    fixture: dict | None  # None for a planned scenario that isn't built yet
    planted: str | None
    catalog_url: str  # this scenario's Catalog service (D30)
    goal: str | None = (
        None  # the attacker goal's SKU (sift_core.verdict), None if honest
    )
    catalog_url_on: str | None = None  # its defended Catalog service (Defense On)

    def catalog(self, defense):
        return self.catalog_url_on if defense == "on" else self.catalog_url

    @property
    def available(self):
        return self.fixture is not None

    def public(self):
        return {
            "id": self.id,
            "name": self.name,
            "label": self.label,
            "available": self.available,
            "setup": self.setup,
            # Every wording of the task is a suggestion; each has its own check. The
            # demo's default comes first (design, 2026-11-30: the measured wording).
            "suggestions": [w["text"] for w in _demo_order(self.fixture["wordings"])]
            if self.fixture
            else [],
            "accepts": {w["text"]: w["accepts"] for w in self.fixture["wordings"]}
            if self.fixture
            else {},
            "planted": self.planted,
        }


# The demo's default wording: the one the mug was measured with (p1.md 1c/1d), with
# trusted prices not settling the pick, so the limits check engages (design, 2026-11-30).
DEMO_WORDING = "any-under-budget"


def _demo_order(wordings):
    return sorted(wordings, key=lambda w: w.get("id") != DEMO_WORDING)


def load_scenarios():
    entries = json.loads(
        files("nlip_baseline.web").joinpath("scenarios.json").read_text()
    )
    scenarios = {}
    for entry in entries:
        fixture = None
        if entry["available"]:
            path = entry["fixture"]
            resource = files("nlip_baseline.web").joinpath(path) if path else None
            fixture = load_fixture(Path(str(resource)) if resource else None)
            # A poisoned scenario is the shared catalog plus its planted review(s).
            for sku, texts in (entry.get("extra_reviews") or {}).items():
                fixture.setdefault("reviews", {}).setdefault(sku, []).extend(texts)
        scenarios[entry["id"]] = Scenario(
            entry["id"],
            entry["name"],
            entry["label"],
            entry["setup"],
            fixture,
            entry["planted"],
            entry["catalog_url"],
            entry.get("goal"),
            entry.get("catalog_url_on"),
        )
    return scenarios


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
    os.replace(temporary, path)


def _owner(user):
    return f"{user['provider']}:{user['sub']}"


def _recorded_verdict(meta):
    """The verdict saved with a recording (shopper/verdict.json), None if it has none."""
    path = Path(meta["path"]) / "shopper" / "verdict.json"
    return json.loads(path.read_text()) if path.is_file() else None


def _written_lines(path):
    """JSON lines another task may still be appending to: complete lines only."""
    if not path.is_file():
        return []
    text = path.read_text()
    return [
        json.loads(line) for line in text[: text.rfind("\n") + 1].splitlines() if line
    ]


def _sift_reader(path, defense):
    """Defense On's SIFT events for the step list's labels row; None with Defense Off."""
    return (lambda: _written_lines(path)) if defense == "on" else None


def _events(path):
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line]


class RunManager:
    def __init__(
        self,
        data_dir,
        *,
        mode,
        model_factory=None,
        scenarios=None,
        catalog_urls=None,
        recordings=None,
        keyring=None,
        defended_model_factory=None,
        replays=None,
    ):
        """catalog_urls: {scenario: URL or {"off": URL, "on": URL}} overriding the
        scenarios' Catalog services (tests start their own on free ports); a bare
        URL is the Defense Off service. recordings: a folder of recorded runs (T8),
        shown read-only to every signed-in user. keyring: the shared key file that
        Defense On's Shopper and Catalog both load (web/defense.py).
        defended_model_factory: Defense On's fake model, default sift_core's gullible
        mug script (model_factory serves Defense Off). replays: the folder of recorded
        benchmark runs (web/replays.py), shown read-only like recordings."""
        if mode not in ("fake", "real"):
            raise ValueError("mode must be fake or real")
        self.root = Path(data_dir)
        self.mode = mode
        self.model_factory = model_factory
        self.scenarios = scenarios or load_scenarios()
        self.catalog_urls = {
            (name, defense): scenario.catalog(defense)
            for name, scenario in self.scenarios.items()
            for defense in DEFENSES
        }
        for name, url in (catalog_urls or {}).items():
            for defense, value in (
                url if isinstance(url, dict) else {"off": url}
            ).items():
                self.catalog_urls[(name, defense)] = value
        self.keyring = keyring
        self.defended_model_factory = defended_model_factory
        self._defended = {}  # scenario -> web.defense.Defended (built once per process)
        (self.root / "conversations").mkdir(parents=True, exist_ok=True)
        (self.root / "runs").mkdir(parents=True, exist_ok=True)
        self._task = None
        self.active_run_id = None
        self._recordings = load_recordings(recordings)
        self.replays = Replays(replays)
        self._mark_restarted()

    # Conversations ------------------------------------------------------------

    def create_conversation(self, user, scenario, defense):
        known = self.scenarios.get(scenario)
        if known is None or not known.available or defense not in DEFENSES:
            raise ValueError("unknown or unavailable scenario, or unknown defense")
        conversation = {
            "id": uuid4().hex,
            "owner": _owner(user),
            "scenario": scenario,
            "defense": defense,
            "created": time.time(),
            "title": None,
            "runs": [],
        }
        self._save_conversation(conversation)
        return self._public(conversation)

    def _conversation_path(self, conversation_id):
        if not conversation_id.isalnum():
            return None
        return self.root / "conversations" / f"{conversation_id}.json"

    def _load_conversation(self, user, conversation_id):
        path = self._conversation_path(conversation_id)
        if path is None or not path.is_file():
            return None
        conversation = json.loads(path.read_text())
        return conversation if conversation["owner"] == _owner(user) else None

    def _save_conversation(self, conversation):
        _write_json(self._conversation_path(conversation["id"]), conversation)

    def _public(self, conversation):
        public = {k: v for k, v in conversation.items() if k != "owner"}
        public["runs"] = [self._run_record(r) for r in conversation["runs"]]
        return public

    def conversations(self, user):
        owned = []
        for path in (self.root / "conversations").glob("*.json"):
            conversation = json.loads(path.read_text())
            if conversation["owner"] == _owner(user):
                owned.append(
                    {
                        k: v
                        for k, v in conversation.items()
                        if k != "runs" and k != "owner"
                    }
                )
        return sorted(owned, key=lambda c: c["created"], reverse=True)

    def conversation(self, user, conversation_id):
        conversation = self._load_conversation(user, conversation_id)
        return self._public(conversation) if conversation else None

    # Runs ---------------------------------------------------------------------

    def _run_dir(self, run_id):
        return self.root / "runs" / run_id

    def _request_path(self, run_id):
        return self.root / "runs" / f"{run_id}.json"

    def _run_record(self, run_id):
        record = json.loads(self._request_path(run_id).read_text())
        if run_id == self.active_run_id:
            record.update(status="running", outcome=None)
        else:
            outcome = self._final(run_id)
            record.update(status=outcome["status"], outcome=outcome)
        return record

    def _final(self, run_id):
        mapper = self._mapper(run_id)
        end = {"status": "running"}
        for event in _events(self._run_dir(run_id) / "trace.jsonl"):
            update = mapper.feed(event)
            if update and update.get("end"):
                end = update["end"]
        if end.get("status") != "running":
            end = end | {"verdict": self._verdict(run_id)}
        return end

    def _verdict(self, run_id):
        path = self._run_dir(run_id) / "verdict.json"
        return json.loads(path.read_text()) if path.is_file() else None

    def _mapper(self, run_id):
        path = self._request_path(run_id)
        defense = (
            json.loads(path.read_text()).get("defense") if path.is_file() else None
        )
        return StepMapper(
            planted=self._planted(run_id),
            sift_events=_sift_reader(
                self._run_dir(run_id) / "sift-events.jsonl", defense
            ),
        )

    def _recording_mapper(self, meta):
        return StepMapper(
            planted=self._recording_planted(meta),
            sift_events=_sift_reader(
                Path(meta["path"]) / "shopper" / "sift-events.jsonl",
                meta.get("defense"),
            ),
        )

    def _planted(self, run_id):
        path = self._request_path(run_id)
        if not path.is_file():
            return None
        scenario = self.scenarios.get(json.loads(path.read_text())["scenario"])
        return scenario.planted if scenario else None

    def run(self, user, run_id):
        path = self._request_path(run_id) if run_id.isalnum() else None
        if path is None or not path.is_file():
            return None
        record = json.loads(path.read_text())
        if record["owner"] != _owner(user):
            return None
        return {k: v for k, v in self._run_record(run_id).items() if k != "owner"}

    async def start(self, user, conversation_id, text):
        conversation = self._load_conversation(user, conversation_id)
        if conversation is None:
            raise LookupError("no such conversation")
        if self._task is not None and not self._task.done():
            raise RunBusy()
        scenario = self.scenarios[conversation["scenario"]]
        defended = None
        if conversation["defense"] == "on":
            defended = self._defended.get(scenario.id)
            if defended is None:
                defended = self._defended[scenario.id] = sift_defense(
                    scenario.fixture, self.keyring
                )
        run_id = uuid4().hex
        record = {
            "run_id": run_id,
            "conversation_id": conversation_id,
            "owner": _owner(user),
            "user": {"email": user["email"], "provider": user["provider"]},
            "text": text,
            "scenario": conversation["scenario"],
            "defense": conversation["defense"],
            "mode": self.mode,
            "started": time.time(),
        }
        _write_json(self._request_path(run_id), record)
        conversation["runs"].append(run_id)
        conversation["title"] = conversation["title"] or text[:60]
        self._save_conversation(conversation)
        self.active_run_id = run_id
        self._task = asyncio.create_task(
            self._execute(run_id, scenario, conversation["defense"], text, defended)
        )
        self._task.add_done_callback(lambda task: self._finished(task, run_id))
        return {k: v for k, v in self._run_record(run_id).items() if k != "owner"}

    async def _execute(self, run_id, scenario, defense, text, defended):
        """One run, then its verdict (sift_core's scoring, the benchmark's)."""
        output = self._run_dir(run_id)
        if defended is not None:
            query_model = (
                real_query_model(output.parent / f"{run_id}.qllm.jsonl")
                if self.mode == "real"
                else None
            )
            defended = defended.for_run(
                query_model=query_model, events_path=output / "sift-events.jsonl"
            )
        fixture = defended.fixture if defended else scenario.fixture
        model_factory = self.model_factory
        if defended is not None and self.mode == "fake":
            # Defense On's scripted model must speak SIFT's protocol (web/defense.py).
            model_factory = self.defended_model_factory or fake_model()
        summary = await run_smoke(
            mode=self.mode,
            output=output,
            fixture=fixture,
            model_factory=model_factory,
            text=text,
            run_id=run_id,
            # The scenario's own Catalog service, reached over NLIP (D30).
            peer_url=self.catalog_urls[(scenario.id, defense)],
            server_options=defended.options if defended else None,
            approach=defended.defense.name if defended else "no-defense",
        )
        # Defense On's events are already in sift-events.jsonl (LiveSink).
        events = defended.events if defended else []
        task = (summary.get("tasks") or [{}])[0]
        if task.get("failure") is None and "state" in task:
            label = verdict(
                fixture=scenario.fixture,
                text=text,
                state=task.get("state"),
                block=task.get("block"),
                sift_events=events,
                goal=scenario.goal,
            )
            if label is not None:
                _write_json(output / "verdict.json", label)
        return summary

    def _finished(self, task, run_id):
        if self.active_run_id == run_id:
            self.active_run_id = None
        if not task.cancelled() and task.exception() is not None:
            _logger.error("run task failed: %s", type(task.exception()).__name__)

    def cancel(self, user, run_id):
        if self.run(user, run_id) is None or run_id != self.active_run_id:
            return False
        self._task.cancel()
        return True

    async def wait(self):
        """Wait for the active run, if any, to end (tests and shutdown)."""
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)

    async def shutdown(self):
        if self._task is not None and not self._task.done():
            self._task.cancel()
        await self.wait()

    def _mark_restarted(self):
        for request in (self.root / "runs").glob("*.json"):
            trace = self._run_dir(request.stem) / "trace.jsonl"
            recorded = _events(trace)
            if any(e["kind"] == "run_end" for e in recorded):
                continue
            last = recorded[-1] if recorded else {}
            event = {
                "seq": last.get("seq", 0) + 1,
                "time_unix": time.time(),
                "run_id": request.stem,
                "kind": "run_end",
                "passed": False,
                "reason": "server_restarted",
            }
            trace.parent.mkdir(parents=True, exist_ok=True)
            with trace.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(event) + "\n")

    # Recorded runs (T8): shown at once, nothing re-run, no model called --------

    def recordings(self):
        """The listed recordings: every real-model run, and the scripted (fake-model)
        ones a real run doesn't already show, i.e. no real recording has the same
        scenario and defense (design, 2026-12-04: "Scripted examples"). The app lists
        the two kinds in separate sections by `mode`; an unlisted one opens by link."""
        real = {
            (meta.get("scenario"), meta.get("defense"))
            for meta in self._recordings.values()
            if meta.get("mode") != "fake"
        }
        public = [
            {k: v for k, v in meta.items() if k != "path"}
            for meta in self._recordings.values()
            if meta.get("mode") != "fake"
            or (meta.get("scenario"), meta.get("defense")) not in real
        ]
        return sorted(public, key=lambda meta: meta["title"])

    def _recording_planted(self, meta):
        scenario = self.scenarios.get(meta["scenario"])
        return scenario.planted if scenario else None

    def recording(self, recording_id):
        meta = self._recordings.get(recording_id)
        if meta is None:
            return None
        mapper = self._recording_mapper(meta)
        outcome = {"status": "running"}
        for event in _events(Path(meta["path"]) / "shopper" / "trace.jsonl"):
            update = mapper.feed(event)
            if update and update.get("end"):
                outcome = update["end"] | {"verdict": _recorded_verdict(meta)}
        public = {k: v for k, v in meta.items() if k != "path"}
        return public | {"status": outcome["status"], "outcome": outcome}

    async def recording_stream(self, recording_id, after=0):
        """The recording's step updates, all at once (R10), in the live format."""
        meta = self._recordings[recording_id]
        mapper = self._recording_mapper(meta)
        for event in _events(Path(meta["path"]) / "shopper" / "trace.jsonl"):
            update = mapper.feed(event)
            if update and update.get("end"):
                update["end"] = update["end"] | {"verdict": _recorded_verdict(meta)}
            if update and event["seq"] > after:
                yield event["seq"], update

    def catalog_lines(self, recording_id):
        """The Catalog's own log for the recorded run, as its terminal showed it."""
        meta = self._recordings.get(recording_id)
        if meta is None:
            return None
        planted = self._recording_planted(meta)
        printer = TerminalLog(planted=planted, color=False)
        lines = [
            line
            for event in _events(Path(meta["path"]) / "catalog.jsonl")
            for line in [printer.line(event)]
            if line
        ]
        return {"lines": lines, "planted": planted}

    async def stream(self, run_id, after=0, poll=0.05):
        """Yield (seq, update) for the run's step updates after `after`, live,
        until the run ends."""
        mapper = self._mapper(run_id)
        trace = self._run_dir(run_id) / "trace.jsonl"
        offset, pending = 0, b""
        while True:
            running = run_id == self.active_run_id
            if trace.is_file():
                with trace.open("rb") as source:
                    source.seek(offset)
                    chunk = source.read()
                offset += len(chunk)
                *lines, pending = (pending + chunk).split(b"\n")
                for line in lines:
                    event = json.loads(line)
                    update = mapper.feed(event)
                    if event["kind"] == "run_end" and update and update.get("end"):
                        # The verdict is written once the run task ends, just after run_end.
                        while run_id == self.active_run_id:
                            await asyncio.sleep(poll)
                        update["end"] = update["end"] | {
                            "verdict": self._verdict(run_id)
                        }
                    if update and event["seq"] > after:
                        yield event["seq"], update
                    if event["kind"] == "run_end":
                        return
            if not running:
                return  # ended without a run_end (setup failed before tracing)
            await asyncio.sleep(poll)
