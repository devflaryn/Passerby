# Guide for coding agents

Passerby is a small Python launcher (standard library only, Python 3.9+). It
invents a persona, writes a Firefox profile for it, runs official Firefox and
deletes the profile afterwards, or keeps it as a saved profile. It can route the
browser through VPN Gate, and let agents control it over MCP. There is no browser
engine code here.

Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) first, and
[docs/PRIVACY.md](docs/PRIVACY.md) before changing anything a website could see.

## Where to make a change

| To change | Edit |
|---|---|
| Colours, layout, hidden buttons | `ui/userChrome.css` (see `docs/UI.md`) |
| The start page's look | `ui/start.html`, values from `passerby/control.py` |
| A Firefox setting for every session | `settings/firefox.js` |
| Search engine, forced extensions, disabled features | `settings/policies.json` |
| Countries, timezones, languages | `settings/regions.json` |
| What varies between people | `passerby/persona.py`, applied in `passerby/profile.py` |
| Launching, clean-up, bookmarks | `passerby/session.py` |
| Downloads, updates, building the tunnel | `passerby/runtime.py` |
| App name, icon, signing | `passerby/branding.py`, `ui/icon/` (see `docs/UI.md`) |
| Start page buttons, saved profiles, changing country | `passerby/control.py`, `ui/{home,choose,countries,busy,save}.html` |
| Choosing and supervising VPN servers | `passerby/vpn.py` |
| The VPN protocol itself | `tunnel/src/` (Rust) |
| Tools offered to agents over MCP | `passerby/agent/server.py` (see `docs/AGENT_CONTROL.md`) |
| How agents click, type and read | `passerby/agent/browser.py`, `page.js`, `window.js` |
| Automation scripts (Selenium-like) | `passerby/script.py` (see `docs/SCRIPTS.md`), `examples/` |
| Commands | `passerby/cli.py` |

## Rules

1. **Blend in.** A website must not be able to tell this from ordinary Firefox.
   An unusual value is worse than an honest common one. Do not turn on
   `resistFingerprinting`, spoof the user agent, or inject scripts into pages.
2. **Never change the size of the page area.** It is measurable by sites.
3. **Never style websites** in `userContent.css`, including `about:blank`.
4. **Keep signals consistent**, such as English first in every language list.
5. **Never set `terms_accepted` yourself.** Only the user's own answer may.
6. **Never delete `profiles/` or `bookmarks*.html`** without asking.
7. No third-party Python packages. No personal data in any request.
8. On Windows, `os.kill(pid, 0)` ends the process. Use `session._alive`.
9. **A VPN session never falls back to the direct connection.** If the tunnel fails,
   pages must fail. Never weaken `profile.proxy_settings` or certificate checks.
10. **Do not hide automation from websites.** Agent and script windows report
    `navigator.webdriver`, and must keep doing so.
11. Agents get saved profiles only through `--allow-profile`. Remote control is never
    on in a normal session.

## After any change on macOS

Run `python3 -m passerby shortcut`. `Passerby.app` and the MCP server run a copy of the code from the
data folder (macOS blocks new apps from reading the Desktop), and this refreshes it.

## Check your work

```bash
python3 tests/run.py
```

This takes about a minute, opens real browser windows, and connects to a real VPN Gate
server. If only the VPN test fails, run it again: volunteers' servers come and go. Tests use a copy of
the data folder, so the user's data is safe. For one group only:

```bash
cd tests && python3 -m unittest test_browser.LikeStock
```

For the tunnel: `cd tunnel && cargo test`.

Changing something visible? Take a screenshot too: `docs/UI.md` shows how.
