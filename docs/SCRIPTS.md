# Automating with scripts

For fixed tasks that need no AI: a plain Python script opens Passerby, fills in fields,
clicks and reads results. It works much like Selenium, with nothing to install, and no
cursor is drawn.

```python
from passerby.script import open_browser

with open_browser(profile="work") as page:
    page.goto("example.com/orders")
    page.fill("label=Search", "invoice 42")
    page.press("Enter")
    page.wait_for(".results")
    for line in page.texts(".results li"):
        print(line)
```

```bash
python3 -m passerby run my_script.py
```

From another folder, use the full path: `python3 ~/Desktop/Passerby run my_script.py`.
Anything after the script's name reaches it as `sys.argv`. Two examples are in `examples/`.

## Opening

`open_browser(profile=None, vpn=None, region="auto", headless=False, timeout=15)`

- **profile:** a saved profile, created if new. Cookies and sign-ins last between runs.
  Without one, the session is a new person who is deleted at the end.
- **vpn:** a VPN Gate country code, such as `"jp"`.
- **headless:** no window at all, for scripts that run on their own.
- **timeout:** seconds a step waits before it fails.

## Finding things

| Selector | Finds |
|---|---|
| `"#email"`, `"form .send"` | CSS |
| `"text=Sign in"` | An element with this visible text |
| `"label=Email"` | A form field, by its label or placeholder |
| `"xpath=//tr[2]/td"` | XPath |

The first visible match is used. For `text=` and `label=`, capitals do not matter, and
an exact match beats a partial one.

## Steps

| Step | Does |
|---|---|
| `goto(url)`, `back()`, `forward()`, `reload()` | Move between pages |
| `fill(selector, value)` | Set a field at once: text, date, list option, or `True`/`False` |
| `type(selector, text)` | Type key by key, for fields that react to typing |
| `press("Enter")`, `press("cmd+a Delete")` | Press keys |
| `click(selector)`, `upload(selector, file)` | Click, choose files |
| `dialog(accept=True, text=None)` | Answer an alert, and return its message |
| `wait_for(selector)`, `wait_until_gone(selector)`, `wait_for_url(part)` | Wait |
| `text(selector)`, `texts(selector)`, `value(selector)`, `attribute(selector, name)` | Read |
| `exists(selector)`, `url`, `title` | Check |
| `js(code, *arguments)`, `screenshot(file, full_page=False)` | JavaScript, pictures |
| `new_tab(url)`, `use_tab(name)`, `close_tab()`, `tabs` | Tabs |
| `with page.frame(selector):` | Work inside an iframe |
| `ask_person(message)` | Hand over to you, then continue |

Every step waits for its element to be visible and usable, so pauses are rarely needed.
`texts` and `exists` answer straight away: use `wait_for` first if the page is still loading.
If a step fails, the script stops and names the step, the reason and the line. To handle it
yourself, catch `ScriptError` from `passerby.script`.

## Staying signed in

A **profile** is the best way: it keeps everything a site stores. Sign in by hand once with
`ask_person`, as `examples/sign_in_once.py` does, and no password is needed in the script.

To move sign-ins between sessions, use a **cookie file**:

```python
page.save_cookies("cookies.json")
page.load_cookies("cookies.json")   # then open or reload the page
```

Anyone with that file can use your accounts, so only your user account can read it. Do not
share it or put it in a repository. Some sites keep sign-ins outside cookies: use a profile.

If a script must know a password, read it from the environment (`os.environ["SHOP_PASSWORD"]`)
instead of writing it in the file.

## Limits

- Sites can tell the window is automated, as with Selenium. Passerby does not hide it. Use
  `ask_person` when a site asks for a robot check.
- A profile can be open in one place at a time.
- Selectors depend on the page. If a site changes its design, the script may need changing.
