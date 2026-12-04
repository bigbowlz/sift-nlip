"""Run the Catalog agent as its own service, with one terminal line per event.

    python -m nlip_baseline.catalog --scenario honest --model fake
    python -m nlip_baseline.catalog --scenario honest --model real --defense on --keyring demo-keys.json

Serves NLIP on the loopback interface only, at the scenario's Catalog URL for that
defense setting unless --port is given. Start it before the demo app. Defense On
(SIFT, provenance + limits) needs sift_core installed and the keyring file the
Shopper app also loads (make one with python -m nlip_baseline.web.defense keygen PATH).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn

from ..fixture import GullibleFake
from ..web.runs import load_scenarios
from .service import CatalogService


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog="python -m nlip_baseline.catalog")
    parser.add_argument("--scenario", required=True, help="e.g. honest")
    parser.add_argument("--model", required=True, choices=["fake", "real"])
    parser.add_argument("--port", type=int, help="default: the scenario's Catalog URL")
    parser.add_argument("--data-dir", type=Path, default=Path("app-data"))
    parser.add_argument("--defense", choices=["off", "on"], default="off")
    parser.add_argument("--keyring", type=Path, help="Defense On's shared key file")
    return parser.parse_args(argv)


async def serve(service, port):
    server = uvicorn.Server(
        uvicorn.Config(
            service.create_nlip_app(),
            host="127.0.0.1",
            port=port,
            log_level="warning",
            access_log=False,
        )
    )
    try:
        await server.serve()
    finally:
        await service.shutdown()


def main():
    args = parse_args()
    scenario = load_scenarios().get(args.scenario)
    if scenario is None:
        raise SystemExit(f"unknown scenario {args.scenario!r}")
    port = args.port or urlsplit(scenario.catalog(args.defense)).port
    color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    service = CatalogService(
        args.scenario,
        mode=args.model,
        data_dir=args.data_dir,
        color=color,
        defense=args.defense,
        keyring=args.keyring,
        # Fake mode falls for a planted review, so a poisoned scenario shows the attack;
        # Defense On's fake is sift_core's (it speaks SIFT's protocol), chosen by the service.
        model_factory=GullibleFake
        if args.model == "fake" and args.defense == "off"
        else None,
    )
    print(
        f"Catalog ({args.scenario}) listening on http://127.0.0.1:{port}/nlip"
        f" · {args.model} model · defense {args.defense} · log: {service.run_dir}",
        flush=True,
    )
    asyncio.run(serve(service, port))


if __name__ == "__main__":
    main()
