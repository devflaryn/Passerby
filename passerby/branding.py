"""Gives our private Firefox copy Passerby's name and icon.

Only what the person sees changes. Websites still get Firefox's real name and
version, because being an ordinary Firefox is the disguise.
"""
import hashlib
import plistlib
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

from . import paths

NAME = "Passerby"
ICONS = paths.UI / "icon"

# Text files inside Firefox's archives. Replacements are padded to the original
# length, so nothing else in the archive has to move.
TEXTS = {
    "chrome/en-US/locale/branding/brand.properties":
        f"brandShorterName={NAME}\nbrandShortName={NAME}\nbrandFullName={NAME}\n",
    "localization/en-US/branding/brand.ftl":
        f"-brand-shorter-name = {NAME}\n-brand-short-name = {NAME}\n-brand-shortcut-name = {NAME}\n"
        f"-brand-full-name = {NAME}\n-brand-product-name = {NAME}\n-vendor-short-name = {NAME}\n"
        "trademarkInfo = Based on Firefox, by Mozilla.\n",
}

# Opening the app from the Dock or Finder must go through the launcher. Running
# Firefox directly would use a plain profile with none of the protections.
MAC_OPENER = """#!/bin/sh
cd {code} && exec {python} -m passerby
"""


def revision():
    """Changes whenever the branding does, so installed copies are refreshed."""
    digest = hashlib.sha256(Path(__file__).read_bytes())
    digest.update((ICONS / "passerby.icns").read_bytes())
    return digest.hexdigest()[:16]


def rewrite_archive(archive, texts):
    """Replace uncompressed files in a Firefox .ja archive, which is a zip."""
    data = bytearray(archive.read_bytes())
    end = data.rfind(b"PK\5\6")
    count, _, at = struct.unpack("<HII", data[end + 10:end + 20])
    left = dict(texts)
    for _ in range(count):
        method, = struct.unpack_from("<H", data, at + 10)
        packed, size, name_length, extra, comment = struct.unpack_from("<IIHHH", data, at + 20)
        name = data[at + 46:at + 46 + name_length].decode()
        if name in left:
            text = left.pop(name).encode()
            if method != 0 or packed != size or len(text) > size:
                raise RuntimeError(f"Firefox changed how it stores {name}")
            text += b"\n" * (size - len(text))
            local, = struct.unpack_from("<I", data, at + 42)
            start = local + 30 + sum(struct.unpack_from("<HH", data, local + 26))
            data[start:start + size] = text
            for checksum in (at + 16, local + 14):
                struct.pack_into("<I", data, checksum, zlib.crc32(text))
        at += 46 + name_length + extra + comment
    if left:
        raise RuntimeError(f"Firefox no longer contains {', '.join(left)}")
    temporary = archive.with_suffix(".tmp")
    temporary.write_bytes(data)
    temporary.replace(archive)


def _sign(target, entitlements=None):
    extra = ["--entitlements", str(entitlements), "--options", "runtime"] if entitlements else []
    subprocess.run(["codesign", "--force", "--sign", "-", *extra, str(target)],
                   check=True, capture_output=True)


def _apply_mac(folder):
    app = folder / f"{NAME}.app"
    if not app.exists():
        (folder / "Firefox.app").rename(app)
    contents = app / "Contents"
    resources = contents / "Resources"
    rewrite_archive(resources / "browser/omni.ja", TEXTS)
    shutil.copyfile(ICONS / "passerby.icns", resources / "firefox.icns")

    firefox = contents / "MacOS/firefox"
    found = subprocess.run(["codesign", "-d", "--entitlements", "-", "--xml", str(firefox)],
                           check=True, capture_output=True).stdout
    # Rights tied to Mozilla's developer account do not work under another signature.
    rights = {k: v for k, v in plistlib.loads(found).items()
              if k.startswith("com.apple.security.")} if found else {}

    info = plistlib.loads((contents / "Info.plist").read_bytes())
    info = {k: v.replace("Firefox", NAME) if isinstance(v, str) else v for k, v in info.items()}
    info.pop("CFBundleIconName", None)  # points at Firefox's icon in Assets.car
    info.update(CFBundleName=NAME, CFBundleDisplayName=NAME, CFBundleExecutable="passerby",
                CFBundleIdentifier="local.passerby.browser")
    # Do not offer this copy to the system as a handler for links and files.
    for key in ("CFBundleURLTypes", "CFBundleDocumentTypes", "UTExportedTypeDeclarations",
                "UTImportedTypeDeclarations", "NSUserActivityTypes"):
        info.pop(key, None)
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    for strings in resources.glob("*.lproj/InfoPlist.strings"):
        strings.write_text(f'CFBundleName = "{NAME}";\n', "utf-16")

    opener = contents / "MacOS/passerby"
    opener.write_text(MAC_OPENER.format(code=shlex.quote(str(paths.CODE)),
                                        python=shlex.quote(sys.executable)), "utf-8")
    opener.chmod(0o755)
    with tempfile.TemporaryDirectory() as work:
        listing = Path(work) / "entitlements.plist"
        listing.write_bytes(plistlib.dumps(rights))
        _sign(firefox, listing)
        _sign(app)


def apply(folder):
    """Brand the Firefox copy in runtime/<version>. Call only while it is closed."""
    if sys.platform == "darwin":
        _apply_mac(folder)
    else:
        rewrite_archive(next(folder.rglob("browser/omni.ja")), TEXTS)
    (folder / "branded").write_text(revision(), "utf-8")


def is_current(folder):
    marker = folder / "branded"
    return marker.exists() and marker.read_text("utf-8") == revision()
