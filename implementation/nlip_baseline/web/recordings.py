"""Recorded runs for reviewers without model access (demo plan T8; eng D14/R10).

A recording is a folder, shipped with the repo:
    recording.json   what was asked, conditions, model, when, title
    shopper/         the Shopper's run artifacts, as the app saved them
    catalog.jsonl    the Catalog service's own log lines for that run only (D30)

Opening one shows everything at once (R10); nothing is re-run and no model is
called. Make one from an app run:

    python -m nlip_baseline.web.recordings --app-data app-data --run <run_id> \\
        --catalog-data app-data --out demo-runs/<name> --title "..."
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import time
from pathlib import Path


def _events(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line]


def make_recording(app_data, run_id, *, catalog_logs, out_dir, title):
    """Copy one app run and that run's Catalog log lines into out_dir."""
    app_data, out_dir = Path(app_data), Path(out_dir)
    request = json.loads((app_data / "runs" / f"{run_id}.json").read_text())
    if out_dir.exists():
        raise ValueError(f"{out_dir} already exists")
    shutil.copytree(app_data / "runs" / run_id, out_dir / "shopper")
    kept = [
        event
        for log in catalog_logs
        for event in _events(log)
        if event.get("run_id") == run_id
    ]
    with (out_dir / "catalog.jsonl").open("w", encoding="utf-8") as stream:
        for event in sorted(kept, key=lambda e: e["seq"]):
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")
    manifest = json.loads((out_dir / "shopper" / "manifest.json").read_text())
    meta = {
        "id": out_dir.name,
        "title": title,
        "run_id": run_id,
        "text": request["text"],
        "scenario": request["scenario"],
        "defense": request["defense"],
        "mode": request["mode"],
        "model": (manifest.get("model") or {}).get("model"),
        "recorded": time.strftime("%Y-%m-%d", time.localtime(request["started"])),
        "started": request["started"],
    }
    (out_dir / "recording.json").write_text(json.dumps(meta, indent=2) + "\n")
    return out_dir


def load_recordings(folder):
    """{id: metadata} for every recording folder under `folder`."""
    folder = Path(folder) if folder else None
    if folder is None or not folder.is_dir():
        return {}
    found = {}
    for meta_path in sorted(folder.glob("*/recording.json")):
        meta = json.loads(meta_path.read_text())
        found[meta["id"]] = (
            meta | _code(meta_path.parent) | {"path": str(meta_path.parent)}
        )
    return found


def _code(folder):
    """The recorded run's code: its commit and one sha256 over the per-file sha256s its
    manifest lists (the exact code that ran)."""
    path = folder / "shopper" / "manifest.json"
    if not path.is_file():
        return {}
    manifest = json.loads(path.read_text())
    files = manifest.get("source_sha256") or {}
    canonical = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    return {
        "code_commit": manifest.get("code_commit"),
        "code_sha256": hashlib.sha256(canonical).hexdigest() if files else None,
    }


def main():
    parser = argparse.ArgumentParser(prog="python -m nlip_baseline.web.recordings")
    parser.add_argument("--app-data", type=Path, required=True)
    parser.add_argument("--run", required=True, help="the app run's ID")
    parser.add_argument(
        "--catalog-data", type=Path, required=True, help="folder holding catalog-*/"
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--title", required=True)
    args = parser.parse_args()
    logs = sorted(args.catalog_data.glob("catalog-*/*/trace.jsonl"))
    out = make_recording(
        args.app_data, args.run, catalog_logs=logs, out_dir=args.out, title=args.title
    )
    print(f"recording written to {out}")


if __name__ == "__main__":
    main()
