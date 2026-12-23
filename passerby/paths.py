"""Where Passerby keeps things on disk.

Source code lives in the repository. Everything generated lives in one data
folder outside it, so deleting that folder resets Passerby completely.
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = ROOT / "settings"
UI = ROOT / "ui"


def _data_dir():
    if os.environ.get("PASSERBY_DATA"):  # used by the tests
        return Path(os.environ["PASSERBY_DATA"]).resolve()
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Passerby"
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "Passerby"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "passerby"


DATA = _data_dir()
RUNTIME = DATA / "runtime"        # one folder per downloaded Firefox version
SESSIONS = DATA / "sessions"      # throwaway profiles, deleted when Firefox quits
PROFILES = DATA / "profiles"      # saved profiles, each with its own lasting persona
BIN = DATA / "bin"                # the compiled VPN tunnel
CODE = DATA / "app"               # macOS: the copy of this code that Passerby.app runs
SERVERS = DATA / "vpngate.json"   # last VPN Gate server list
HOME = DATA / "home"              # stands in for the home folder inside Firefox
UBLOCK = DATA / "ublock.xpi"
BOOKMARKS = DATA / "bookmarks.html"
STATE = DATA / "state.json"

DEFAULTS = {
    "region": "auto",         # a key of settings/regions.json, or "auto"
    "terms_accepted": False,  # set only by the person answering the prompt
    "firefox": None,          # installed version
    "ublock": None,           # installed version
    "last_update_check": 0,
}


def load_state():
    try:
        return {**DEFAULTS, **json.loads(STATE.read_text("utf-8"))}
    except FileNotFoundError:
        return dict(DEFAULTS)


def save_state(**changes):
    state = {**load_state(), **changes}
    DATA.mkdir(parents=True, exist_ok=True)
    temporary = STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2), "utf-8")
    temporary.replace(STATE)
    return state
