"""Downloads, verifies and unpacks Firefox and uBlock Origin.

Both come straight from Mozilla and are checked against the SHA-256 Mozilla
publishes. New versions go in a new folder, so an update never disturbs a
running browser: the next launch simply picks up the new one.
"""
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import branding, paths

VERSIONS_URL = "https://product-details.mozilla.org/1.0/firefox_versions.json"
RELEASES_URL = "https://download-installer.cdn.mozilla.net/pub/firefox/releases"
UBLOCK_URL = "https://addons.mozilla.org/api/v5/addons/addon/ublock-origin/"
CHECK_EVERY = 24 * 60 * 60  # seconds between update checks


def _open(url):
    # A generic client name: requests should say nothing about the user.
    return urllib.request.urlopen(
        urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=60)


def _download(url, target, sha256):
    digest = hashlib.sha256()
    with _open(url) as response, open(target, "wb") as out:
        for chunk in iter(lambda: response.read(1 << 20), b""):
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != sha256:
        Path(target).unlink()
        raise RuntimeError(f"Checksum mismatch for {url}. The download was deleted.")


def release_file(version, system=sys.platform, machine=None):
    """Path of the installer inside Mozilla's release folder."""
    arm = (machine or platform.machine()).lower() in ("arm64", "aarch64")
    if system == "darwin":
        return f"mac/en-US/Firefox {version}.dmg"
    if system == "win32":
        return f"{'win64-aarch64' if arm else 'win64'}/en-US/Firefox Setup {version}.exe"
    return f"{'linux-aarch64' if arm else 'linux-x86_64'}/en-US/firefox-{version}.tar.xz"


def published_sha256(version, name):
    with _open(f"{RELEASES_URL}/{version}/SHA256SUMS") as response:
        for line in response.read().decode().splitlines():
            digest, _, listed = line.partition("  ")
            if listed == name:
                return digest
    raise RuntimeError(f"Mozilla lists no checksum for {name}")


def _unpack(archive, target):
    if sys.platform == "darwin":
        with tempfile.TemporaryDirectory() as mount:
            subprocess.run(["hdiutil", "attach", "-quiet", "-nobrowse", "-readonly",
                            "-mountpoint", mount, str(archive)], check=True)
            try:
                app = target / "Firefox.app"
                subprocess.run(["ditto", f"{mount}/Firefox.app", str(app)], check=True)
            finally:
                subprocess.run(["hdiutil", "detach", "-quiet", mount], check=True)
        # Check Mozilla's signature now: adding policies.json later alters the bundle.
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    elif sys.platform == "win32":
        subprocess.run([str(archive), f"/ExtractDir={target}"], check=True)
    else:
        with tarfile.open(archive) as tar:
            tar.extractall(target)


def firefox_binary(version):
    folder = paths.RUNTIME / version
    if sys.platform == "darwin":
        app = folder / f"{branding.NAME}.app"
        return (app if app.exists() else folder / "Firefox.app") / "Contents/MacOS/firefox"
    if sys.platform == "win32":
        return next(folder.rglob("firefox.exe"), folder / "firefox.exe")
    return folder / "firefox/firefox"


def policies_path(version):
    binary = firefox_binary(version)
    base = binary.parent.parent / "Resources" if sys.platform == "darwin" else binary.parent
    return base / "distribution/policies.json"


def _install_firefox(version, say):
    say(f"Downloading Firefox {version} from Mozilla...")
    name = release_file(version)
    paths.RUNTIME.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=paths.RUNTIME) as work:
        archive = Path(work) / Path(name).name
        _download(f"{RELEASES_URL}/{version}/{urllib.parse.quote(name)}", archive,
                  published_sha256(version, name))
        unpacked = Path(work) / "unpacked"
        unpacked.mkdir()
        _unpack(archive, unpacked)
        branding.apply(unpacked)
        target = paths.RUNTIME / version
        shutil.rmtree(target, ignore_errors=True)
        unpacked.rename(target)
    paths.save_state(firefox=version)


def _install_ublock(info, say):
    say(f"Downloading uBlock Origin {info['version']} from Mozilla Add-ons...")
    temporary = paths.UBLOCK.with_suffix(".tmp")
    _download(info["file"]["url"], temporary, info["file"]["hash"].split(":", 1)[1])
    temporary.replace(paths.UBLOCK)
    paths.save_state(ublock=info["version"])


def update(say=print):
    """Install or update both. Returns True when something changed."""
    paths.DATA.mkdir(parents=True, exist_ok=True)
    state = paths.load_state()
    with _open(VERSIONS_URL) as response:
        latest = json.load(response)["LATEST_FIREFOX_VERSION"]
    with _open(UBLOCK_URL) as response:
        ublock = json.load(response)["current_version"]
    changed = False
    if state["firefox"] != latest or not firefox_binary(latest).exists():
        _install_firefox(latest, say)
        changed = True
    if state["ublock"] != ublock["version"] or not paths.UBLOCK.exists():
        _install_ublock(ublock, say)
        changed = True
    paths.save_state(last_update_check=int(time.time()))
    return changed


def update_due(state):
    return time.time() - state["last_update_check"] > CHECK_EVERY


def remove_old_versions():
    """Delete superseded Firefox copies. Call only while no session is running."""
    current = paths.load_state()["firefox"]
    if paths.RUNTIME.exists():
        for folder in paths.RUNTIME.iterdir():
            if folder.name != current:
                shutil.rmtree(folder, ignore_errors=True)


def refresh_branding():
    """Bring an older copy up to date. Call only while no session is running."""
    folder = paths.RUNTIME / paths.load_state()["firefox"]
    if not branding.is_current(folder):
        branding.apply(folder)


# --- VPN tunnel ---------------------------------------------------------------

def tunnel_binary():
    return paths.BIN / ("passerby-tunnel.exe" if sys.platform == "win32" else "passerby-tunnel")


def build_tunnel(say=print):
    """Compile tunnel/ when it is missing or its source changed."""
    source = paths.ROOT / "tunnel"
    digest = hashlib.sha256()
    for file in sorted([source / "Cargo.toml", source / "Cargo.lock", *(source / "src").glob("*.rs")]):
        digest.update(file.read_bytes())
    marker = paths.BIN / "tunnel.sha256"
    if tunnel_binary().exists() and marker.exists() and marker.read_text() == digest.hexdigest():
        return
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo/bin/cargo")
    if not Path(cargo).exists():
        raise RuntimeError("The VPN needs Rust to be built once. Install it from https://rustup.rs")
    say("Building the VPN tunnel (about a minute, once)...")
    with tempfile.TemporaryDirectory(prefix="passerby-build-") as work:
        built = subprocess.run([cargo, "build", "--release", "--locked", "--target-dir", work],
                               cwd=source, capture_output=True, text=True)
        if built.returncode:
            raise RuntimeError(f"Building the VPN tunnel failed:\n{built.stderr[-2000:]}")
        paths.BIN.mkdir(parents=True, exist_ok=True)
        fresh = tunnel_binary().with_suffix(".new")
        shutil.copy2(Path(work) / "release" / tunnel_binary().name, fresh)
        fresh.replace(tunnel_binary())
    marker.write_text(digest.hexdigest())


def write_policies(version, terms_accepted):
    """Render settings/policies.json into the Firefox copy."""
    policies = json.loads((paths.SETTINGS / "policies.json").read_text("utf-8"))
    rules = policies["policies"]
    rules["ExtensionSettings"]["uBlock0@raymondhill.net"]["install_url"] = paths.UBLOCK.as_uri()
    if terms_accepted:
        rules["SkipTermsOfUse"] = True
    target = policies_path(version)
    text = json.dumps(policies, indent=2)
    # macOS may forbid changing an app that has already run, so write only when needed.
    if target.exists() and target.read_text("utf-8") == text:
        return
    try:
        target.parent.mkdir(exist_ok=True)
        target.write_text(text, "utf-8")
    except PermissionError as error:
        if sys.platform != "darwin":
            raise
        raise RuntimeError(
            "macOS blocked a change to Passerby's Firefox copy. In System Settings > Privacy & "
            "Security > App Management, allow the app you started this from, then try again.") from error

