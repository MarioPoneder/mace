"""Install MACE as a user-level systemd service or macOS LaunchAgent (`mace install-service`)."""

import os
import plistlib
import subprocess
import sys
from pathlib import Path

from .util import atomic_write

LABEL = "local.mace"


def quote(value):
    return (
        '"' + str(value).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'
    )


def launch_agent(executable, data_dir, origin=None):
    # launchd does not read shell profiles. Include both Homebrew install prefixes.
    search_path = os.pathsep.join(
        [
            str(executable.parent),
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/usr/bin",
            "/bin",
            "/usr/sbin",
            "/sbin",
        ]
    )
    return {
        "Label": LABEL,
        "ProgramArguments": [
            str(executable),
            "serve",
            "--host",
            "127.0.0.1",
            "--port",
            "7820",
            "--data-dir",
            str(data_dir),
            *(["--public-origin", origin] if origin else []),
        ],
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 3,
        "Umask": 0o077,
        "EnvironmentVariables": {"PATH": search_path},
        "StandardOutPath": str(data_dir / "service.stdout.log"),
        "StandardErrorPath": str(data_dir / "service.stderr.log"),
    }


def install_macos(executable, data_dir, start, origin=None):
    path = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
    atomic_write(path, plistlib.dumps(launch_agent(executable, data_dir, origin)))
    target = f"gui/{os.getuid()}"
    if start:
        # A loaded job must be removed before a replacement plist can be loaded.
        loaded = subprocess.run(["launchctl", "print", f"{target}/{LABEL}"], capture_output=True)
        if loaded.returncode == 0:
            subprocess.run(["launchctl", "bootout", f"{target}/{LABEL}"], check=True)
        subprocess.run(["launchctl", "enable", f"{target}/{LABEL}"], check=True)
        subprocess.run(["launchctl", "bootstrap", target, str(path)], check=True)
    print(f"Installed {path}")
    print(f"Status: launchctl print {target}/{LABEL}")
    print(f"Logs: {data_dir / 'service.stderr.log'}")


def install_linux(executable, data_dir, start, origin=None):
    extra = f" --public-origin {quote(origin)}" if origin else ""
    unit = f"""[Unit]
Description=MACE local knowledge service
After=network.target

[Service]
Type=simple
ExecStart={quote(executable)} serve --host 127.0.0.1 --port 7820 --data-dir {quote(data_dir)}{extra}
Restart=on-failure
RestartSec=3
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
RuntimeDirectory=mace
RuntimeDirectoryMode=0700
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths={quote(data_dir)}

[Install]
WantedBy=default.target
"""
    path = Path.home() / ".config/systemd/user/mace.service"
    atomic_write(path, unit.encode())
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    if start:
        subprocess.run(["systemctl", "--user", "enable", "--now", "mace.service"], check=True)
    print(f"Installed {path}")
    print("Status: systemctl --user status mace")


def install(data_dir, start=False, origin=None):
    """Install the service for the mace executable of the running Python environment.

    Raises ValueError with a message for the user when the request cannot be met.
    """
    if sys.platform not in {"linux", "darwin"}:
        raise ValueError("User services require Linux (systemd) or macOS (launchd).")
    executable = Path(sys.executable).parent / "mace"
    if not executable.is_file():
        raise ValueError("Run this from the Python environment where mace-local is installed.")
    data_dir = Path(data_dir).expanduser().resolve()
    if any((p / ".git").exists() for p in [data_dir, *data_dir.parents]):
        raise ValueError("Runtime data must be outside a source repository.")
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    installer = install_macos if sys.platform == "darwin" else install_linux
    installer(executable, data_dir, start, origin)
    print(f'Pair your browser using: "{executable}" pair --data-dir "{data_dir}"')
