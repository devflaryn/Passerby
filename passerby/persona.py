"""Invents the ordinary person each session appears to be.

A persona only changes things that really do vary between people with the same
computer. Everything else is left alone, because an honest common value is a
better disguise than an invented one that contradicts another signal.
docs/PRIVACY.md lists each signal and why it is or is not changed.
"""
import json
import random

from . import paths

_random = random.SystemRandom()

# Interface tint only, so sessions are easy to tell apart. Sites cannot see it.
TINTS = {"moss": 145, "slate": 215, "clay": 25, "plum": 320, "brass": 80, "teal": 190}


def regions():
    return json.loads((paths.SETTINGS / "regions.json").read_text("utf-8"))


def create(region="auto", vpn=None):
    """Return a new persona as a plain, JSON-safe dict.

    "auto" keeps the computer's own timezone, which matches its real IP address.
    With your own VPN, pass the region of its server. `vpn` is a VPN Gate country
    code: the persona then lives there, and always connects through there.
    """
    region = vpn or region
    if region == "auto":
        place, timezone, languages = "Your area", None, "en-US, en"
    else:
        chosen = regions()[region]
        place = chosen["name"]
        timezone = _random.choice(chosen["timezones"])
        languages = _random.choice(chosen["languages"])
    tint = _random.choice(list(TINTS))
    return {
        "name": f"{tint.title()} {_random.randint(100, 999)}",
        "tint": tint,
        "region": region,
        "vpn": vpn,
        "place": place,
        "timezone": timezone,    # None: use the computer's
        "languages": languages,  # Accept-Language and navigator.languages
        "dark": _random.random() < 0.5,
        # People drag windows to arbitrary sizes, so any size in range is normal.
        "width": _random.randint(1120, 1400),
        "height": _random.randint(720, 850),
        "x": _random.randint(10, 60),
        "y": _random.randint(35, 60),
    }


def relocate(persona, region="auto", vpn=None):
    """The same person after moving: only what depends on the country changes."""
    there = create(region, vpn)
    return {**persona, **{k: there[k] for k in ("region", "vpn", "place", "timezone", "languages")}}
