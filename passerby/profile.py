"""Turns a persona into a Firefox profile folder.

Files written: persona.json, user.js (settings), xulstore.json (window size) and
chrome/ (the interface). The start page is served by control.py.
"""
import json
import shutil
from pathlib import Path

from . import paths, persona as personas

BROWSER_WINDOW = "chrome://browser/content/browser.xhtml"


# Saved profiles are meant to be lived in, so they may remember things.
SAVED_PROFILE = {
    "signon.rememberSignons": True,
    "browser.formfill.enable": True,
}


def proxy_settings(port):
    """Send everything through the VPN tunnel, and nothing at all if it is down."""
    return {
        "network.proxy.type": 1,
        "network.proxy.socks": "127.0.0.1",
        "network.proxy.socks_port": port,
        "network.proxy.socks_version": 5,
        "network.proxy.socks_remote_dns": True,   # look up names inside the VPN
        "network.proxy.socks5_remote_dns": True,
        "network.proxy.no_proxies_on": "",
        "network.proxy.failover_direct": False,   # never retry without the proxy
        "network.proxy.allow_bypass": False,
        "network.dns.disableIPv6": True,
        "network.http.http3.enable": False,       # UDP cannot pass through the tunnel
        "media.peerconnection.ice.proxy_only": True,
    }


def _forget_proxy(profile):
    """Firefox remembers the VPN's settings, so remove them for a direct connection."""
    remembered = profile / "prefs.js"
    if remembered.exists():
        names = tuple(f'user_pref("{name}"' for name in proxy_settings(0))
        lines = remembered.read_text("utf-8").splitlines(keepends=True)
        remembered.write_text("".join(line for line in lines if not line.startswith(names)), "utf-8")


def persona_settings(persona, bookmarks, home):
    settings = {
        "intl.accept_languages": persona["languages"],
        "layout.css.prefers-color-scheme.content-override": 0 if persona["dark"] else 1,
        "browser.startup.homepage": home,
        # Firefox runs with a stand-in home folder, so name the real Downloads.
        "browser.download.folderList": 2,
        "browser.download.dir": str(Path.home() / "Downloads"),
    }
    if bookmarks:
        settings.update({
            "browser.bookmarks.file": str(bookmarks),
            "browser.places.importBookmarksHTML": True,
            "browser.bookmarks.autoExportHTML": True,
        })
    return settings


def write(profile, persona, bookmarks=None, home="about:blank", saved=False, proxy=None, extra=None,
          restart=False):
    """Create or refresh the profile folder.

    home   address of the start page     saved  this is a lasting profile
    proxy  port of the VPN tunnel        extra  more settings, added last
    restart  the same session goes on: bring its tabs and window size back
    """
    chrome = profile / "chrome"
    chrome.mkdir(parents=True, exist_ok=True)
    (profile / "persona.json").write_text(json.dumps(persona, indent=2), "utf-8")

    settings = {**persona_settings(persona, bookmarks, home), **(SAVED_PROFILE if saved else {}),
                **(proxy_settings(proxy) if proxy else {"network.proxy.type": 5}), **(extra or {})}
    if restart:
        settings["browser.sessionstore.resume_session_once"] = True
    if not proxy:
        _forget_proxy(profile)
    lines = [f"user_pref({json.dumps(k)}, {json.dumps(v)});" for k, v in settings.items()]
    shared = (paths.SETTINGS / "firefox.js").read_text("utf-8")
    (profile / "user.js").write_text(
        shared + "\n// --- This persona ---\n" + "\n".join(lines) + "\n", "utf-8")

    if not restart:
        _write_window(profile, persona)
    for name in ("userChrome.css", "userContent.css"):
        shutil.copyfile(paths.UI / name, chrome / name)
    hue = personas.TINTS[persona["tint"]]
    (chrome / "persona.css").write_text(f":root {{ --pb-hue: {hue}; }}\n", "utf-8")


def _write_window(profile, persona):
    window = {k: str(persona[v]) for k, v in
              {"width": "width", "height": "height", "screenX": "x", "screenY": "y"}.items()}
    (profile / "xulstore.json").write_text(
        json.dumps({BROWSER_WINDOW: {"main-window": {**window, "sizemode": "normal"}}}), "utf-8")
