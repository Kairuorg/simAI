"""Command-line entry point: ``python -m simai <command>``."""

import argparse
import asyncio
import sys

import uvicorn
from pydantic import ValidationError

from simai.core.config import ConfigError, check_bind_safety, get_settings
from simai.core.logging import configure_logging
from simai.runtime.background import run_worker
from simai.vault.keyring import generate_key_line


def _serve() -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    check_bind_safety(settings)
    uvicorn.run(
        "simai.api.app:create_app",
        factory=True,
        host=settings.bind_host,
        port=settings.bind_port,
        workers=1,  # setup code and rate limiter are per-process (see ADR-0004)
        proxy_headers=True,
        forwarded_allow_ips=settings.trusted_proxies,
        log_config=None,
        server_header=False,
    )
    return 0


def _worker() -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    asyncio.run(run_worker(settings))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="simai")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve", help="Run the API server")
    sub.add_parser("worker", help="Run background jobs and the scheduler")
    sub.add_parser("gen-master-key", help="Print a new master key line (version 1)")
    sub.add_parser("check-config", help="Validate configuration and exit")
    reset = sub.add_parser(
        "reset-mfa", help="Remove an account's second factors and sign it out everywhere"
    )
    reset.add_argument("--email", required=True)
    args = parser.parse_args(argv)

    try:
        if args.command == "serve":
            return _serve()
        if args.command == "worker":
            return _worker()
        if args.command == "gen-master-key":
            print(generate_key_line(1))
            return 0
        if args.command == "check-config":
            check_bind_safety(get_settings())
            print("configuration ok")
            return 0
        if args.command == "reset-mfa":
            from simai.runtime.admin import reset_mfa  # noqa: PLC0415 - database only here

            if not asyncio.run(reset_mfa(get_settings(), args.email)):
                print("no account with that email", file=sys.stderr)
                return 1
            print("second factors removed; all sessions signed out")
            return 0
    except (ConfigError, ValidationError) as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
