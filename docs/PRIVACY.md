# What websites see, and why

The aim is to look like an ordinary Firefox user who isn't you. Values were
measured in Firefox 162 on macOS with `tests/probe.js`.

| Signal | What Passerby does | Why |
|---|---|---|
| Cookies, storage, cache | Deleted with the profile; separated per site while open | Strongest link between visits |
| Canvas | Firefox changes it per profile, stable during a session | Built into Strict mode |
| Timezone | From the region, or your own | Should fit the IP address |
| Languages | English first, sometimes a local second language | Dates follow the English build |
| Window size, light or dark pages | Random per persona | Really does vary between people |
| CPU cores | Firefox rounds it (10 becomes 8) | Built into Strict mode |
| Graphics chip | Firefox reports a broad group ("Apple M1, or similar") | Shared by many Macs |
| Fonts | Firefox limits what sites can detect | Built in |
| Audio | Unchanged | Same for similar computers |
| Browser version, system | Unchanged | Lying here is easy to catch |
| Local network address | Hidden by Firefox in video-call connections | Built in |
| Camera, microphone, location | Site has to ask, as usual | Blocking outright is unusual |

## What remains

- **IP address.** The biggest one. With `--vpn`, sites see the volunteer's address
  and the persona's timezone matches its country. If the tunnel drops, pages stop
  loading. With your own VPN, use `--region` and turn on its kill switch.
- **What VPN Gate can see.** The volunteer sees the names of the sites you visit and
  any unencrypted traffic, and servers keep logs. Sites can also look up that the
  address belongs to VPN Gate.
- **Changing country in the middle of a session** keeps your cookies, so a site can see
  that the same visitor has moved. To be unconnected, open a window as someone new.
- **Saved profiles** are recognisable on purpose: cookies stay. They show the invented
  person, not a random new one, and never more about your computer than Passerby mode.
  Their canvas fingerprint still changes at every start, as in ordinary Firefox.
- **Agent windows** tell sites they are automated. Do not use them to blend in.
- **Screen size and Dock size.** Sites can see the space left beside the Dock. An
  unusual Dock size is a small clue. Firefox's override for this reports `0 x 0`,
  which is worse, so it is not used.
- **Similar traits across sessions.** Graphics, audio, screen and version stay the
  same. Many people share them, but with one IP address they still help link you.
- **Ad blocking** can be noticed by sites.
- **Behaviour.** Accounts, typing style, and visiting the same sites in one session.
- **DNS.** Encrypted DNS goes to Firefox's default provider, falling back to the
  system's if it fails.

## Left off on purpose

`resistFingerprinting` (looks like Tor Browser), Global Privacy Control and Do Not
Track headers (rare, so identifying), user agent spoofing (contradicted by dozens of
other details), blocking WebRTC or WebGL (unusual), and changing pages with scripts
(detectable).

Passerby makes ordinary tracking much harder. It is not built for situations where
being identified would put you in danger: use Tor Browser for those.
