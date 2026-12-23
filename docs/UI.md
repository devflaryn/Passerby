# Changing the interface

`ui/userChrome.css` styles the browser window. `passerby/profile.py` copies it into
each new profile, so changes show up at the next launch.

- **Colour:** all colours derive from `--pb-hue`, set per persona from `TINTS` in
  `passerby/persona.py`. Change lightness and strength in the `--pb-*` variables.
- **Show a hidden button:** remove its name from the "Kept out of sight" list.
- **Light or dark** follows the computer. The *page* theme belongs to the persona.
- **Page area:** never change its size. See "Page" in the stylesheet.

## Logo and app icon

`ui/icon/passerby.svg` is the original. After changing it, remake the others on a Mac:

```bash
cd ui/icon && mkdir p.iconset
for s in 16 32 128 256 512; do
  sips -s format png -z $s $s passerby.svg --out p.iconset/icon_${s}x$s.png
  sips -s format png -z $((s*2)) $((s*2)) passerby.svg --out p.iconset/icon_${s}x$s@2x.png
done
iconutil -c icns p.iconset -o passerby.icns && cp p.iconset/icon_256x256.png passerby.png && rm -r p.iconset
```

`passerby.ico` (Windows) needs any converter. The app's name is `NAME` in
`passerby/branding.py`. Installed copies refresh at the next launch.

## Find an element's name

In `about:config`, set `devtools.chrome.enabled` and
`devtools.debugger.remote-enabled` to true. Then press Cmd+Option+Shift+I
(Ctrl+Alt+Shift+I elsewhere) to inspect the browser window itself.

## Take a screenshot

Save as `tests/shot.py`, then run `python3 tests/shot.py`:

```python
import base64, time
from browser import visit

def use(browser, persona, profile):
    browser.go("https://example.com/")
    time.sleep(2)
    browser.context("chrome")  # the whole window, not just the page
    open("shot.png", "wb").write(base64.b64decode(browser.screenshot()))

visit(use)
```

The striped address bar and robot icon only appear under remote control.
