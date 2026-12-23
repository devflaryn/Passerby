# How Passerby works

## One launch, start to finish

1. `cli.py` reads the command. On first run, `setup` asks before downloading and
   asks about Firefox's terms of use.
2. `session.run` deletes throwaway sessions left by a crash. If nothing is running,
   it also removes old Firefox versions and refreshes the name and icon.
3. `runtime.write_policies` renders `settings/policies.json` into our Firefox copy, if it changed.
4. `persona.create` invents a person. A saved profile reuses its own.
5. With a VPN, `vpn.Tunnel` connects first. If it cannot, nothing opens.
6. `control.Control` starts the server behind the start page.
7. `profile.write` turns all this into a Firefox profile, and Firefox starts with
   it, the persona's timezone and a stand-in home folder.
8. Once a day, `runtime.update` checks for new versions while you browse. The next
   launch uses them.
9. When Firefox quits, bookmarks are saved. The profile is then deleted, or moved to
   `profiles/` if the person chose to keep it.

## The VPN

```
Firefox -> relay (vpn.py) -> passerby-tunnel -> VPN Gate server -> website
```

`passerby-tunnel` speaks the OpenVPN protocol and contains its own small network
stack, so it needs no administrator rights and affects only this browser. It checks
the server's certificate against its name. `vpn.py` tries four servers at once, keeps
the first that works, and finds another if it drops. The relay's port stays the same
throughout. While there is no connection the relay refuses everything.

## Changing country, and choosing a profile

Firefox reads its timezone only when it starts, and a timezone that contradicts the
address would give the person away. So changing country restarts Firefox:

1. `Control.go` connects the new tunnel while the old connection stays in use. If that
   fails, nothing has changed.
2. It leaves a `Change` and asks Firefox to quit normally, which saves the tabs.
3. `session._session` sees the `Change`, stops the old tunnel, applies
   `personas.relocate`, and starts Firefox again in the same folder.

"Who's browsing?" is a throwaway session's start page. "Someone new" simply carries on
in it. Choosing a profile ends it, and `session.run` opens the profile instead.

## The control page

The start page is served from `127.0.0.1` at a random port, under a random token.
Requests must have the right token, `Host` and `Origin`, so websites cannot use it.
It is absent when an agent controls the window.

## Data folder

macOS: `~/Library/Application Support/Passerby`. Windows: `%LOCALAPPDATA%\Passerby`.
Linux: `~/.local/share/passerby`. Set `PASSERBY_DATA` to use another.

| Item | Contents |
|---|---|
| `runtime/<version>/` | Firefox, checked against Mozilla's checksum |
| `sessions/<random>/` | Throwaway profiles, only while open |
| `profiles/<name>/` | Saved profiles |
| `home/` | Stand-in home folder for Firefox |
| `app/` | macOS: the copy of the code that `Passerby.app` and agents run, refreshed by `shortcut` |
| `bin/`, `vpngate.json` | The built VPN tunnel and the last server list |
| `ublock.xpi`, `state.json`, `passerby.log` | Blocker, launcher settings, update log |
| `bookmarks.html` | Shared by throwaway sessions |

A profile contains `persona.json`, `user.js`, `xulstore.json` (window size),
`chrome/` (interface) and `passerby.pids` (who is using it).

## Decisions worth knowing

- **Settings, not a fork.** Compiling Firefox takes tens of GB and a rebuild for
  every security update. Its built-in protections turned out to be enough.
- **Stand-in home folder.** Keeps Passerby apart from a normal Firefox. macOS can
  also refuse our copy access to the usual `Application Support/Firefox`. As a
  result, Downloads has to be named explicitly in `profile.py`.
- **Firefox's own updater is off.** Ours swaps in a whole new verified version,
  which is safe while sessions are open and keeps the policy file in place.
- **Signature.** Mozilla's is verified right after unpacking. `branding.py` then changes
  the name and icon and signs the copy again for this computer only. Adding the policy
  file makes `codesign --verify` report a changed resource. This is expected.
- **The app's main program is a script** on macOS. If someone keeps the Dock icon and
  clicks it later, it opens the launcher instead of an unprotected Firefox.
- **Bookmarks.** Firefox's `NoDefaultBookmarks` policy also blocks our import, so
  we always supply a file instead. If two sessions both change bookmarks, the
  second is saved as a separate dated file.
