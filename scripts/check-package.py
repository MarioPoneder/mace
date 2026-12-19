"""Check the built packages in dist/ as a user would get them.

Fails unless there is exactly one wheel and one sdist for the current version, both contain the
browser UI, and the wheel installs into a clean virtual environment (pinned dependencies, pip
check) and serves the UI and /api/health with that version.
"""

import json
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from mace import __version__ as VERSION  # noqa: E402


def fail(message):
    print(f"check-package: {message}", file=sys.stderr)
    sys.exit(1)


def one(pattern):
    found = sorted((ROOT / "dist").glob(pattern))
    if len(found) != 1:
        fail(f"expected one dist/{pattern}, found {[p.name for p in found]}. Clean dist/ and build again.")
    return found[0]


wheel = one(f"mace_local-{VERSION}-py3-none-any.whl")
sdist = one(f"mace_local-{VERSION}.tar.gz")
if len(list((ROOT / "dist").iterdir())) != 2:
    fail("dist/ holds files from another build. Clean it and build again.")

names = zipfile.ZipFile(wheel).namelist()
if "mace/static/index.html" not in names or not any(n.endswith(".js") for n in names if "static/" in n):
    fail(f"{wheel.name} has no browser UI. Build the frontend (npm run build) before the package.")
if f"mace_local-{VERSION}/src/mace/static/index.html" not in tarfile.open(sdist).getnames():
    fail(f"{sdist.name} has no browser UI. Build the frontend (npm run build) before the package.")

with tempfile.TemporaryDirectory(prefix="mace-pkg-") as tmp:
    tmp = Path(tmp)
    venv = tmp / "venv"
    subprocess.run([sys.executable, "-m", "venv", venv], check=True)
    py = venv / "bin" / "python"
    pip = [py, "-m", "pip", "--disable-pip-version-check", "-q"]
    subprocess.run([*pip, "install", "--require-hashes", "-r", ROOT / "requirements.lock"], check=True)
    subprocess.run([*pip, "install", "--no-deps", wheel], check=True)
    # Fails when pyproject.toml pins a version that requirements.lock does not install.
    checked = subprocess.run([py, "-m", "pip", "check"], capture_output=True, text=True)
    if checked.returncode:
        fail(
            "pyproject.toml and requirements.lock disagree:\n"
            + checked.stdout
            + "Change the pin in both files; the lock's header has the command that refreshes its hashes."
        )
    shown = subprocess.run([venv / "bin" / "mace", "--version"], check=True, capture_output=True, text=True)
    if shown.stdout.strip() != f"mace {VERSION}":
        fail(f"mace --version printed {shown.stdout.strip()!r}, expected 'mace {VERSION}'.")

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log = open(tmp / "serve.log", "w")
    server = subprocess.Popen(
        [venv / "bin" / "mace", "serve", "--port", str(port), "--data-dir", tmp / "data"],
        stdout=log,
        stderr=subprocess.STDOUT,
        cwd=tmp,  # Not the checkout, so the installed package is what runs.
    )
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(60):
            try:
                health = json.load(urllib.request.urlopen(base + "/api/health", timeout=2))
                break
            except OSError:
                if server.poll() is not None:
                    fail("mace serve exited:\n" + (tmp / "serve.log").read_text())
                time.sleep(0.5)
        else:
            fail("mace serve did not answer /api/health within 30 seconds.")
        if health != {"ok": True, "version": VERSION}:
            fail(f"/api/health returned {health}, expected version {VERSION}.")
        page = urllib.request.urlopen(base + "/", timeout=5).read().decode()
        if "<div id=" not in page:
            fail("The installed package does not serve the browser UI.")
    finally:
        server.terminate()
        server.wait(timeout=10)
        log.close()

print(f"check-package: {wheel.name} and {sdist.name} are complete; the wheel installs and serves {VERSION}.")
