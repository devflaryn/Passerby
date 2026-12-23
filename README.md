<img src="ui/icon/passerby.svg" width="96" alt="">

# Passerby

A browser that is a different ordinary person each time you open it. It runs on
official Firefox, with a lighter interface, and forgets everything when you quit.

- **Passerby mode:** every launch is someone new.
- **Profiles:** keep a person you like, with their sign-ins.
- **VPN:** connect through a VPN Gate volunteer, for this browser only.
- **Scripts:** automate fixed tasks in Python, with no AI. See [docs/SCRIPTS.md](docs/SCRIPTS.md).
- **Agents:** let an AI agent use the browser over MCP, with a cursor you can watch.

## Start

Needs Python 3.9 or newer. The VPN also needs [Rust](https://rustup.rs), once, to
build its tunnel.

```bash
python3 -m passerby setup      # downloads Firefox and uBlock Origin from Mozilla
python3 -m passerby            # opens the browser
python3 -m passerby shortcut   # creates something to double-click
```

On Windows, type `py` instead of `python3`.

**Quit the browser to end a session.** On a Mac use Cmd+Q: closing the window
leaves it running, and the session is only deleted once it quits.

## Use

If you have saved profiles, Passerby first asks who is browsing. Otherwise it opens
straight away as someone new.

**Choose a country** on the start page lists every country VPN Gate has a server in at
that moment. You stay the same person: the browser restarts by itself in a few seconds
and brings your tabs and sign-ins back. A saved profile remembers its new country.

The start page can also save the current person as a profile. From a terminal:

| Command | What it does |
|---|---|
| `python3 -m passerby` | Ask which profile, or open as someone new if none are saved |
| `python3 -m passerby open --new` | Passerby mode without asking: nothing kept except bookmarks |
| `python3 -m passerby open --vpn jp` | Someone new in Japan, connected through Japan |
| `python3 -m passerby open --profile work` | A saved profile, created if it is new |
| `python3 -m passerby open --profile tokyo --vpn jp` | Open a profile through Japan, and remember that |
| `python3 -m passerby profiles` | List saved profiles |
| `python3 -m passerby forget work` | Delete one |
| `python3 -m passerby countries` | List VPN Gate countries |
| `python3 -m passerby open --region de` | A person in Germany, to match your own VPN |
| `python3 -m passerby run job.py` | Run an automation script |
| `python3 -m passerby connect` | Show how to connect an AI agent |
| `python3 -m passerby update` | Update now (otherwise checked daily) |

A saved profile keeps cookies, history, passwords and its own bookmarks. It also
keeps its invented person, so sites recognise the profile but not your real setup.

## About VPN Gate

[VPN Gate](https://www.vpngate.net) is a free University of Tsukuba project run on
volunteers' computers. It hides your address from websites. But the volunteer can see
which sites you visit, servers keep connection logs, speeds vary, and some sites block
them. Use a VPN you trust for anything sensitive.

## What it cannot hide

- **Your IP address**, unless you use a VPN.
- **Who you are once you sign in.**
- **That you use Firefox** on your type of computer, with your screen size.

[docs/PRIVACY.md](docs/PRIVACY.md) covers each signal in detail.

## How light is it?

With the same five news and reference sites open, Passerby ran 15 processes and
stock Firefox 27, but memory in use was about the same (1.55 GB and 1.6 GB, one
run on macOS). The interface is lighter; the engine is still Firefox.

## Status

Tested on macOS (Apple silicon). The Windows and Linux code has not been run yet. On
Windows, the running browser keeps Firefox's icon in the taskbar.

Passerby is based on Firefox by Mozilla and is not affiliated with Mozilla.
