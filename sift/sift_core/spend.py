"""Spend on a paid endpoint, counted from the wire logs, and the stop at a cap (the author's
conditional go, 2026-11-30: stop at $40 spend or a first-hour projection over $40).

- Tokens come from every HTTP 200 reply's `usage` in a run's http.jsonl and in the quarantined
  LLM's log beside it, for finished runs, retried attempts and runs still going.
- Cost is tokens x price, with no cache discount (the price list shows no cache price). Two
  price sets are reported for DeepSeek V4.1 Flash on Yotta, in $ per 1M tokens:
  - off-peak 0.0825 in / 0.33 out (GET /api/maas/models, probed 2026-11-30 inside the window);
  - peak 0.165 / 0.66 (twice that: Yotta bills off-peak at half price).
  Under the off-peak lock every call goes out inside the window, so off-peak is the expected
  bill. The cap is checked against the peak figure, so the bill can't pass the cap even if a
  call were billed at peak.
- `by_send_time` prices each reply by the time its request was sent: off-peak 22:00 to 08:00
  UTC+8 (Yotta's page), peak otherwise. It is the expected bill for a batch that runs with the
  lock lifted (the author, 2026-12-02, the DeepSeek re-run only). Yotta doesn't say whether a call is
  priced by its start or its end; a reply whose send time isn't in the log counts as peak.
- `measure run --max-usd X --spend-dir D ...` starts no new item once the peak-priced spend over
  the listed directories reaches X, lets the runs in flight finish, and exits 76.

    python -m sift_core.spend --dir runs/deepseek/p1 [--dir ...] [--total-runs N]

prints the first-hour report's numbers for those directories: runs finished, wall time median,
p90 and p99, spend at both price sets, HTTP statuses, requests outside the window, and with
--total-runs the projected spend and hours left.
"""

from __future__ import annotations

import argparse
import base64
import json
import statistics
from collections import Counter
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from .jsonl import read_jsonl

PRICES_PER_1M = {"deepseek-v4.1-flash": {"off_peak": (0.0825, 0.33), "peak": (0.165, 0.66)}}
BILLING_ZONE = ZoneInfo("Asia/Shanghai")
BILLING_OFF_PEAK = (time(22, 0), time(8, 0))  # Yotta's page: off-peak 22:00 to 08:00 the next day, UTC+8
PRICE_SETS = ("off_peak", "peak")


def price_set_at(time_unix) -> str:
    """The price set a request sent at this time is billed at; unknown times count as peak."""
    if time_unix is None:
        return "peak"
    sent = datetime.fromtimestamp(time_unix, BILLING_ZONE).time()
    return "off_peak" if sent >= BILLING_OFF_PEAK[0] or sent < BILLING_OFF_PEAK[1] else "peak"


def _empty() -> dict:
    return {"prompt": 0, "completion": 0, "replies": 0}
CAP_EXIT = 76
NOT_FINAL = (".infra-failed-", ".unfinished-")


def log_tokens(path: Path) -> dict:
    """{"prompt", "completion", "replies", "statuses", "by_send_time"} from one wire log."""
    out = {**_empty(), "statuses": Counter(), "by_send_time": {name: _empty() for name in PRICE_SETS}}
    sent, qllm_sent = {}, None  # request send times: by seq in http.jsonl, the last request in the quarantined LLM's log

    def add(usage, when):
        for bucket in (out, out["by_send_time"][price_set_at(when)]):
            bucket["prompt"] += usage.get("prompt_tokens") or 0
            bucket["completion"] += usage.get("completion_tokens") or 0
            bucket["replies"] += 1

    for entry in read_jsonl(path, missing_ok=True):
        kind = entry.get("kind")
        if kind == "http_request":
            sent[entry.get("seq")] = entry.get("time_unix")
            continue
        if kind == "qllm_request":
            qllm_sent = entry.get("time_unix")
            continue
        if kind == "qllm_response":  # the quarantined LLM's own log (sift_core.qllm): usage is recorded directly
            out["statuses"]["200"] += 1
            add(entry.get("usage") or {}, qllm_sent)
            continue
        if kind == "qllm_backoff":
            out["statuses"][str(entry.get("status"))] += 1
            continue
        if kind != "http_response":
            continue
        out["statuses"][str(entry.get("status"))] += 1
        if entry.get("status") != 200 or not entry.get("body_b64"):
            continue
        try:
            usage = json.loads(base64.b64decode(entry["body_b64"])).get("usage") or {}
        except ValueError:
            continue
        add(usage, sent.get(entry.get("seq")) if "seq" in entry else None)
    return out


class Spend:
    """Tokens over directories of runs. A log is read again only when its size changes, so a
    check before every item stays cheap."""

    def __init__(self, dirs, model: str):
        self.dirs = [Path(d) for d in dirs]
        self.prices = PRICES_PER_1M[model]
        self._cache = {}

    def logs(self):
        for d in self.dirs:
            if d.exists():
                yield from d.glob("*/http.jsonl")
                yield from d.glob("*.qllm.jsonl")

    def tokens(self) -> dict:
        total = {**_empty(), "statuses": Counter(), "by_send_time": {name: _empty() for name in PRICE_SETS}}
        for path in self.logs():
            try:
                size = path.stat().st_size
            except FileNotFoundError:  # a run directory renamed while we looked
                continue
            cached = self._cache.get(path)
            if cached is None or cached[0] != size:
                cached = self._cache[path] = (size, log_tokens(path))
            for key in ("prompt", "completion", "replies"):
                total[key] += cached[1][key]
                for name in PRICE_SETS:
                    total["by_send_time"][name][key] += cached[1]["by_send_time"][name][key]
            total["statuses"].update(cached[1]["statuses"])
        return total

    def usd(self, price_set: str = "peak", tokens: dict | None = None) -> float:
        tokens = tokens or self.tokens()
        price_in, price_out = self.prices[price_set]
        return (tokens["prompt"] * price_in + tokens["completion"] * price_out) / 1e6

    def usd_by_send_time(self, tokens: dict | None = None) -> float:
        """Each reply at the price set of the time its request was sent (module docstring)."""
        tokens = tokens or self.tokens()
        return sum(self.usd(name, tokens["by_send_time"][name]) for name in PRICE_SETS)


def report(dirs, model: str, total_runs: int | None = None) -> dict:
    spend = Spend(dirs, model)
    tokens = spend.tokens()
    finals, attempts, elapsed, outside, failures = 0, 0, [], 0, Counter()
    starts, ends = [], []
    for d in spend.dirs:
        for record_path in sorted(d.glob("*/record.json")):
            record = json.loads(record_path.read_text())
            if any(mark in record_path.parent.name for mark in NOT_FINAL):
                attempts += 1
                continue
            finals += 1
            elapsed.append(record.get("elapsed_seconds") or 0.0)
            yotta = (record.get("measurement") or {}).get("yotta") or {}
            outside += yotta.get("requests_outside_window") or 0
            if yotta.get("first_call_unix"):
                starts.append(yotta["first_call_unix"])
                ends.append(yotta.get("last_call_unix") or yotta["first_call_unix"])
            if record.get("failure"):
                failures[record["failure"]] += 1
    cuts = sorted(elapsed)
    quantile = lambda q: cuts[min(len(cuts) - 1, int(q * len(cuts)))] if cuts else None  # noqa: E731
    out = {"model": model, "dirs": [str(d) for d in spend.dirs], "runs_finished": finals, "attempts_not_scored": attempts,
           "wall_seconds": {"median": statistics.median(cuts) if cuts else None, "p90": quantile(0.90), "p99": quantile(0.99),
                            "max": cuts[-1] if cuts else None},
           "tokens": {"prompt": tokens["prompt"], "completion": tokens["completion"], "replies": tokens["replies"]},
           "usd": {"off_peak": round(spend.usd("off_peak", tokens), 4), "peak": round(spend.usd("peak", tokens), 4),
                   "by_send_time": round(spend.usd_by_send_time(tokens), 4)},
           "replies_by_send_time": {name: tokens["by_send_time"][name]["replies"] for name in PRICE_SETS},
           "http_statuses": dict(tokens["statuses"]), "requests_outside_window": outside,
           "failures_among_finals": dict(failures),
           "first_call_unix": min(starts, default=None), "last_call_unix": max(ends, default=None)}
    if total_runs and finals:
        hours = (max(ends) - min(starts)) / 3600 if starts else None
        out["projection"] = {"total_runs": total_runs,
                             "usd_off_peak": round(out["usd"]["off_peak"] / finals * total_runs, 2),
                             "usd_peak": round(out["usd"]["peak"] / finals * total_runs, 2),
                             "runs_per_hour": round(finals / hours, 1) if hours else None,
                             "hours_left": round((total_runs - finals) / (finals / hours), 2) if hours else None}
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", action="append", required=True, type=Path)
    parser.add_argument("--model", default="deepseek-v4.1-flash", choices=sorted(PRICES_PER_1M))
    parser.add_argument("--total-runs", type=int, help="runs these directories will hold when done, for the projection")
    args = parser.parse_args()
    print(json.dumps(report(args.dir, args.model, args.total_runs), indent=1))


if __name__ == "__main__":
    main()
