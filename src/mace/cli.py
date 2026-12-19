import argparse
import os
import socket
import sys
from pathlib import Path

from . import __version__
from .errors import MaceError
from .origins import public_origin


def default_data_dir():
    if os.environ.get("XDG_DATA_HOME"):
        return Path(os.environ["XDG_DATA_HOME"]) / "mace"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/MACE"
    return Path.home() / ".local/share/mace"


def main():
    parser = argparse.ArgumentParser(prog="mace", description="Local knowledge for people and agents")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Run the localhost service")
    serve.add_argument("--host", default="127.0.0.1", choices=["127.0.0.1", "::1"])
    serve.add_argument("--port", type=int, default=7820)
    serve.add_argument("--data-dir", type=Path, default=default_data_dir())
    serve.add_argument(
        "--public-origin",
        metavar="URL",
        help="Also accept this exact https:// origin of a trusted private reverse proxy "
        "(for example tailscale serve). Never use a public tunnel such as Tailscale Funnel.",
    )
    pair = commands.add_parser("pair", help="Print a fresh short-lived browser pairing code")
    pair.add_argument("--data-dir", type=Path, default=default_data_dir())
    service = commands.add_parser(
        "install-service", help="Start MACE at login: a systemd user service or a macOS LaunchAgent"
    )
    service.add_argument("--data-dir", type=Path, default=default_data_dir())
    service.add_argument("--start", action="store_true", help="Enable and start the service now")
    service.add_argument(
        "--public-origin",
        metavar="URL",
        help="Pass --public-origin to the service: the https:// origin of a trusted private proxy",
    )
    args = parser.parse_args()
    data_dir = args.data_dir.expanduser().resolve()
    if args.command == "install-service":
        from .user_service import install

        origin = None
        try:
            if args.public_origin is not None:
                origin = public_origin(args.public_origin)[0]
            install(data_dir, args.start, origin)
        except ValueError as exc:
            parser.error(str(exc))
        return
    if args.command == "pair":
        try:
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(3)
                pointer = data_dir / "control.path"
                target = pointer.read_text() if pointer.exists() else str(data_dir / "control.sock")
                sock.connect(target)
                sock.sendall(b"pair\n")
                print(sock.recv(256).decode().strip())
        except OSError:
            parser.error("MACE is not running at this data directory.")
        return
    if not 1 <= args.port <= 65535:
        parser.error("Port must be 1–65535.")
    if any((p / ".git").exists() for p in [data_dir, *data_dir.parents]):
        parser.error("Keep runtime data outside a source repository.")
    origin = None
    if args.public_origin is not None:
        try:
            origin = public_origin(args.public_origin)[0]
        except ValueError as exc:
            parser.error(str(exc))
    import logging

    import uvicorn

    try:
        # Importing the service reads the MACE_* limits, which reject invalid values.
        from .api import create_app
    except ValueError as exc:
        parser.error(str(exc))

    # Job failures go to stderr with a time, so a service log shows why an ingestion failed.
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger = logging.getLogger("mace")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    try:
        app = create_app(data_dir, args.port, announce=True, host=args.host, public_origin=origin)
        uvicorn.run(app, host=args.host, port=args.port, access_log=False, proxy_headers=False)
    except MaceError as exc:
        parser.error(exc.message)
