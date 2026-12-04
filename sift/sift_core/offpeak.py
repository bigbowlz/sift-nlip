"""Yotta's off-peak window for the DeepSeek transfer run (the author, 2026-11-30 19:3x CST, "make sure
we only run while non peak"; round2.md §11, archive #d-yotta-deepseek).

Yotta's DeepSeek V4.1 Flash page: off-peak is 22:00 to 08:00 the next day, UTC+8. With a margin at
both edges (Yotta doesn't say whether a call is priced by its start or end), calls go out only
22:05-07:55 Asia/Shanghai, which is 08:05-17:55 CST in December. Times are kept in Asia/Shanghai
(no daylight saving), so a US clock change can't move the window.

Two layers (design accepted 2026-11-30 19:5x CST):
- the runner starts no new item after the cutoff (default 17:30 CST, 25 min before the close;
  set from the first hour's p99 run time) and sleeps until the window opens, in the same process
  and directory;
- a per-request lock (``guard``) refuses any call outside the window by ending the process
  (os._exit), never by raising: construction's harness records every Exception as a run failure
  (harness.py l.493, l.501), which would become a scored or never-rerun record. A run cut this way
  has no record.json, so a resume renames it ``.unfinished-<ts>`` and runs it again.

The lift (the author, 2026-12-02 15:18 CST, option b; round2.md §11): for the DeepSeek re-run only, the
batch may run outside the window so it finishes the same evening. It is a setting named in the
launch command, read in one place (implementation's nlip_baseline) and never a default: unset,
everything above holds. With it set, ``lifted()`` is true, the runner starts items at any hour,
the per-request locks let every call through, and each record says so. ``inside`` stays the plain
window test, so requests outside the window are still counted and reported.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from nlip_baseline import sdk_runtime

# The window is defined once, in implementation's nlip_baseline (b6f475c): make_model's lock
# uses it for every agent's call, and this module for the runner and the quarantined LLM.
TZ = sdk_runtime.YOTTA_ZONE
OPEN, CLOSE = sdk_runtime.YOTTA_OFF_PEAK  # 22:05 / 07:55 Asia/Shanghai = 08:05 / 17:55 CST
DEFAULT_CUTOFF_MINUTES = 25  # last start 07:30 UTC+8 = 17:30 CST
HOSTS = {sdk_runtime.YOTTA_HOST}
EXIT_CODE = sdk_runtime.OFF_PEAK_EXIT  # EX_TEMPFAIL: relaunch the same command in the same directory


def _local(now: datetime | None) -> datetime:
    return (now or datetime.now(timezone.utc)).astimezone(TZ)


def inside(now: datetime | None = None) -> bool:
    """True when a call may go out (22:05-07:55 Asia/Shanghai; the window spans midnight)."""
    return sdk_runtime.yotta_off_peak_now(_local(now))


def lifted() -> bool:
    """True when the launch command lifted the lock for this process (module docstring)."""
    return sdk_runtime.yotta_peak_allowed()


def may_start(now: datetime | None = None, cutoff_minutes: int = DEFAULT_CUTOFF_MINUTES) -> bool:
    """True when a new run may start: inside the window and before CLOSE minus the cutoff, or
    at any hour when the lock is lifted."""
    if lifted():
        return True
    local = _local(now)
    last_start = (datetime.combine(local.date(), CLOSE, TZ) - timedelta(minutes=cutoff_minutes)).time()
    t = local.time()
    return t >= OPEN or t < last_start


def seconds_until_open(now: datetime | None = None) -> float:
    local = _local(now)
    opening = datetime.combine(local.date(), OPEN, TZ)
    if opening <= local:
        opening += timedelta(days=1)
    return (opening - local).total_seconds()


def refuse(where: str) -> None:
    """End the process: a refused call must leave no record (module docstring)."""
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    sys.stderr.write(f"OutsideOffPeak: {where} refused at {stamp} (window 22:05-07:55 Asia/Shanghai); "
                     f"exit {EXIT_CODE}, relaunch the same command at the next opening\n")
    sys.stderr.flush()
    os._exit(EXIT_CODE)


def guard(where: str):
    """An httpx request hook that lets a request through only inside the window, or at any
    hour when the lock is lifted."""

    async def hook(request):
        if not inside() and not lifted():
            refuse(f"{where} {request.method} {request.url.host}")

    return hook


def windowed(*base_urls: str | None) -> bool:
    """True when any of these endpoints is Yotta's gateway (the window applies)."""
    return any(u and urlsplit(u).hostname in HOSTS for u in base_urls)
