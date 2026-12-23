# Letting agents use the browser

`python3 -m passerby connect` prints what to add to Claude Code or another MCP app.

By default an agent opens its own throwaway session. To let it use more:

- **A saved profile:** add `--allow-profile NAME` to the server's command. The agent
  can then act as you on every site that profile is signed in to.
- **Your own window:** start it with `python3 -m passerby open --agent`. The next agent
  to connect uses it, and leaves it open afterwards.

## Tools

| Tool | Use |
|---|---|
| `open_browser`, `close_browser`, `list_options` | Sessions, profiles and VPN countries |
| `navigate`, `tabs_list`, `tabs_create`, `tabs_select`, `tabs_close` | Pages and tabs |
| `read_page`, `find`, `get_page_text` | Elements with refs, and text |
| `computer` | Click, drag, hover, scroll, type, press keys, screenshot, zoom, wait |
| `form_input`, `file_upload`, `handle_dialog` | Fields, files and alerts |
| `javascript`, `read_console`, `read_network` | Inspecting and debugging |
| `resize_window`, `browser_batch` | Window size, and several steps at once |

## How it works

`server.py` speaks MCP over standard input and output. `browser.py` controls Firefox
through two built-in protocols: Marionette for commands and BiDi for console and network
events.

- **Refs** such as `ref_12` name elements until the page changes. `ref_3/ref_7` is
  `ref_7` inside the iframe `ref_3`. They live in a sandbox that pages cannot see.
- **Input** is real browser input (`event.isTrusted` is true). Firefox only delivers it
  to the frame being addressed, so `_frame_under` and `_focused_frame` find that first.
- **The cursor** is drawn in the browser's window by `window.js`, not in the page.
- **Focus:** never ask Firefox to focus a window. It waits until that happens, which
  is forever while the person works in another app.
- **Covered windows:** `session.py` sets `MOZ_WINDOW_OCCLUSION=0` for agent windows.
  Without it, macOS hides the page when other windows cover it, and scrolling stops.

## Safety

- Sites can tell the window is automated, and Passerby does not hide it.
- Only web addresses open: no local files, settings pages or `javascript:` links.
- Agents cannot reach the start page, bookmarks, or profiles that were not allowed.
- The control ports are open on this computer only, and only in agent windows. Other
  programs you run could use them.
- Web pages may contain text meant to trick an agent. The server's instructions warn
  about it, but watch what it does, above all in a signed-in profile.
