"""Start the demo app locally.

    python -m nlip_baseline.web --dev --model fake   # local sign-in, scripted fake model
    python -m nlip_baseline.web --model real         # Google; SIFT_* and NLIP_MODEL_* settings
    ... --keyring demo-keys.json                     # Defense On (SIFT); the Catalog loads the same file

Serves on the loopback interface only. Runs are saved under --data-dir.
"""

from __future__ import annotations

import argparse
import secrets
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn

from .app import create_app
from .auth import AuthSettings, settings_from_env
from .runs import RunManager


def dev_settings(issuer, *, port):
    return AuthSettings(
        provider="dev",
        issuer=issuer,
        client_id="sift-shop-dev",
        client_secret="dev-only-not-secret",
        session_secret=secrets.token_urlsafe(48),  # fresh per start
        base_url=f"http://localhost:{port}",
    )


def bind_address(base_url):
    parts = urlsplit(base_url)
    if parts.hostname not in ("localhost", "127.0.0.1"):
        raise ValueError("the demo app serves on localhost only")
    return "127.0.0.1", parts.port or 80


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog="python -m nlip_baseline.web")
    parser.add_argument(
        "--dev", action="store_true", help="use the local OIDC provider"
    )
    parser.add_argument("--port", type=int, default=8000, help="port in --dev mode")
    parser.add_argument(
        "--model",
        required=True,
        choices=["fake", "real"],
        help="fake: scripted development model; real: the NLIP_MODEL_* endpoint",
    )
    parser.add_argument(
        "--data-dir", type=Path, default=Path("app-data"), help="where runs are saved"
    )
    parser.add_argument(
        "--recordings",
        type=Path,
        default=Path("demo-runs"),
        help="recorded runs shown read-only to every signed-in user (T8)",
    )
    parser.add_argument(
        "--replays",
        type=Path,
        default=Path("demo-runs/benchmark"),
        help="recorded benchmark runs, replayed read-only (web/replays.py)",
    )
    parser.add_argument(
        "--keyring",
        type=Path,
        help="Defense On's shared key file (python -m nlip_baseline.web.defense keygen PATH)",
    )
    return parser.parse_args(argv)


def main():
    args = parse_args()
    from ..fixture import GullibleFake

    runs = RunManager(
        args.data_dir,
        mode=args.model,
        recordings=args.recordings,
        replays=args.replays,
        keyring=args.keyring,
        # Fake mode's Shopper follows the Catalog's pick; with GullibleFake's Catalog a
        # poisoned review lands, so the laptop demo shows the attack (fixture.py).
        model_factory=GullibleFake if args.model == "fake" else None,
    )
    if args.dev:
        from oidc_provider_mock import run_server_in_thread

        with run_server_in_thread(require_nonce=True) as provider:
            settings = dev_settings(
                f"http://localhost:{provider.server_port}", port=args.port
            )
            host, port = bind_address(settings.base_url)
            uvicorn.run(create_app(settings, runs), host=host, port=port)
    else:
        settings = settings_from_env()
        host, port = bind_address(settings.base_url)
        uvicorn.run(create_app(settings, runs), host=host, port=port)


if __name__ == "__main__":
    main()
