"""Runs a real Passerby session under remote control, for the tests."""
import atexit
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]

from passerby.agent.marionette import Marionette  # noqa: E402
from passerby import paths as _real  # noqa: E402

# Work on a copy, so tests never touch the user's bookmarks or identities and
# can run side by side. On macOS the copy is an instant, space-free clone.
if not _real.load_state()["firefox"]:
    sys.exit("Install Firefox first: python3 -m passerby setup")
_copy = Path(tempfile.mkdtemp(prefix="passerby-test-")).resolve()
atexit.register(shutil.rmtree, _copy, ignore_errors=True)
if sys.platform == "darwin":
    subprocess.run(["cp", "-Rc", str(_real.RUNTIME), str(_copy / "runtime")], check=True)
else:
    shutil.copytree(_real.RUNTIME, _copy / "runtime", symlinks=True)
for _file in (_real.UBLOCK, _real.STATE, _real.SERVERS):
    if _file.exists():
        shutil.copyfile(_file, _copy / _file.name)
for _name in ("RUNTIME", "SESSIONS", "PROFILES", "HOME", "UBLOCK", "BOOKMARKS", "STATE", "SERVERS"):
    setattr(_real, _name, _copy / getattr(_real, _name).name)
_real.DATA = _copy

from passerby import session  # noqa: E402


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def visit(use, region="auto", name=None, extra=None, vpn=None, then=(), ask=False):
    """Open a session, call use(browser, persona, profile), quit, return its result.

    Goes through session.run, the same path as a normal launch, so clean-up is
    tested too. Differences from a normal launch: remote control is on, and the
    terms-of-use prompt is hidden with Firefox's own test setting. Nothing is
    accepted on anyone's behalf.

    `then` holds one more function for each time Firefox should restart by itself.
    Every function but the last must cause that; results come back as a list.
    """
    port, box, steps = free_port(), {"result": []}, [use, *then]
    os.environ["MOZ_REMOTE_ALLOW_SYSTEM_ACCESS"] = "1"  # lets tests inspect the interface

    def started(persona, profile):
        browser = Marionette(port)
        box["profile"] = profile
        box["result"].append(steps.pop(0)(browser, persona, profile))
        if steps:
            browser.sock.close()
        else:
            browser.quit()

    session.run(region, name=name, vpn=vpn, ask=ask, arguments=["--marionette"], started=started, extra={
        "marionette.port": port, "remote.prefs.recommended": False,
        "termsofuse.bypassNotification": True, "browser.preonboarding.enabled": False,
        **(extra or {})})
    assert not steps, "Firefox did not restart by itself"
    return (box["result"] if then else box["result"][0]), box["profile"]
