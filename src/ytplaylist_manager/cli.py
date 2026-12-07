"""Command-line entry points.

The main deliverable is the Streamlit app, but a couple of small commands make
setup and troubleshooting easier without the UI.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from ytplaylist_manager.auth import AuthError, clear_credentials, get_credentials
from ytplaylist_manager.config import ConfigError, load_config


def _app_path() -> Path:
    return Path(__file__).resolve().parent / "app.py"


def cmd_run(_: argparse.Namespace) -> int:
    """Launch the Streamlit app."""
    return subprocess.call(
        [sys.executable, "-m", "streamlit", "run", str(_app_path())]
    )


def cmd_auth(args: argparse.Namespace) -> int:
    """Run the OAuth flow (and cache the token) without starting the UI."""
    try:
        get_credentials(interactive=True, open_browser=not args.no_browser)
    except AuthError as exc:
        print(f"Authorization failed: {exc}", file=sys.stderr)
        return 1
    print("Authorized. Token cached.")
    return 0


def cmd_logout(_: argparse.Namespace) -> int:
    clear_credentials()
    print("Cached token cleared.")
    return 0


def cmd_check(_: argparse.Namespace) -> int:
    """Validate the configuration file and report what was found."""
    try:
        config = load_config()
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print("Configuration OK.")
    print(f"  Reference playlists: {len(config.reference_playlists)}")
    for name in config.reference_playlists:
        print(f"    - {name}")
    print(f"  Target playlists: {len(config.target_playlists)}")
    for name in config.target_playlists:
        print(f"    - {name}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ytplaylist-manager")
    sub = parser.add_subparsers(dest="command", required=False)

    sub.add_parser("run", help="Launch the Streamlit app (default).")

    p_auth = sub.add_parser("auth", help="Run the OAuth flow and cache a token.")
    p_auth.add_argument(
        "--no-browser",
        action="store_true",
        help="Use console flow instead of opening a browser (headless).",
    )

    sub.add_parser("logout", help="Delete the cached OAuth token.")
    sub.add_parser("check", help="Validate config.yaml and list playlists.")

    args = parser.parse_args(argv)

    handlers = {
        "run": cmd_run,
        "auth": cmd_auth,
        "logout": cmd_logout,
        "check": cmd_check,
    }
    command = args.command or "run"
    return handlers[command](args)


if __name__ == "__main__":
    raise SystemExit(main())
