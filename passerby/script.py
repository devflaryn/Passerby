"""Automate the browser with ordinary Python scripts. No AI, and no cursor.

    from passerby.script import open_browser

    with open_browser(profile="work") as page:
        page.goto("example.com/login")
        page.fill("label=Email", "me@example.com")
        page.click("text=Sign in")
        page.wait_for_url("/account")

Run it with `python3 -m passerby run my_script.py`. docs/SCRIPTS.md is the guide.
Every step waits until its element is ready, so scripts rarely need pauses.
"""
import base64
import contextlib
import json
import os
import threading
import time
from pathlib import Path

from . import paths
from .agent.browser import ELEMENT, KEYS, Browser, ToolError
from .agent.marionette import RemoteError

TIMEOUT = 15   # seconds a step waits, unless the script says otherwise
# Reasons to stop at once. Anything else may be a page that is still changing.
HOPELESS = {"invalid selector", "invalid argument", "unknown command", "unsupported operation"}


class ScriptError(ToolError):
    """A step that could not be done. The message says which one, and why."""


def open_browser(profile=None, vpn=None, region="auto", headless=False, timeout=TIMEOUT):
    """Open a window and return its Page. Use it in a `with` block, which closes it.

    profile   a saved profile, created if new, that keeps its cookies and sign-ins.
              Without one, the session is thrown away at the end
    vpn       VPN Gate country code, such as "jp"
    headless  no window at all, for scripts that run unattended
    timeout   seconds each step waits before it fails
    """
    state = paths.load_state()
    if not state["firefox"] or not state["terms_accepted"]:  # only a person may accept them
        raise ScriptError("Run \"python3 -m passerby setup\" first.")
    return Page(Browser(profile, vpn, region, ["--headless"] if headless else []), timeout, headless)


class Page:
    """The browser window. Steps act on its current tab.

    Where a step takes a selector, use one of:
        "#email", "form .send"    CSS
        "text=Sign in"            an element with this visible text
        "label=Email"             a form field with this label or placeholder
        "xpath=//tr[2]/td"        XPath
    """

    def __init__(self, browser, timeout=TIMEOUT, headless=False):
        self._browser, self.timeout, self._headless = browser, timeout, headless
        self._closed = False
        # A script that ends without closing must not leave the browser running.
        threading.Thread(target=lambda: (threading.main_thread().join(), self.close()), daemon=False).start()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        """Close the browser. A session without a profile is deleted."""
        if not self._closed:
            self._closed = True
            self._browser.close()

    # --- Waiting ----------------------------------------------------------------

    def _until(self, step, attempt, timeout=None):
        """Repeat `attempt` until it stops raising, or the time is up."""
        limit = self.timeout if timeout is None else timeout
        deadline = time.time() + limit
        while True:
            try:
                return attempt()
            except (ScriptError, RemoteError) as error:
                kind = getattr(error, "kind", "")
                if kind == "unexpected alert open":
                    raise ScriptError(f"{step}: the page is showing a dialog. Answer it with page.dialog().") from None
                if kind in HOPELESS or "SyntaxError" in str(error):
                    raise ScriptError(f"{step}: {error}") from None
                if time.time() >= deadline:
                    raise ScriptError(f"{step}: {error} (waited {limit:g} s, at {self._address()})") from None
            except OSError:
                raise ScriptError(f"{step}: the browser was closed.") from None
            time.sleep(0.1)

    def _address(self):
        try:
            return self.url
        except (RemoteError, OSError):
            return "an unknown address"

    def _find(self, selector, hidden=False):
        found = self._browser.page("locate", selector=selector)
        if not found["refs"]:
            raise ScriptError(f"nothing matches {selector!r}")
        if not hidden and not found["visible"]:
            raise ScriptError(f"{selector!r} is on the page but not visible")
        return found["refs"][0]

    def _element(self, selector, hidden=False):
        ref = self._find(selector, hidden)
        if self._browser.page("look", ref=ref)["disabled"]:
            raise ScriptError(f"{selector!r} is disabled")
        return self._browser.page("element", ref=ref)[ELEMENT]

    def wait_for(self, selector, timeout=None):
        """Wait until something matching is visible."""
        self._until(f"wait_for({selector!r})", lambda: self._find(selector), timeout)

    def wait_until_gone(self, selector, timeout=None):
        """Wait until nothing matching is visible, such as a loading message."""
        def attempt():
            if self._browser.page("locate", selector=selector)["visible"]:
                raise ScriptError("it is still there")
        self._until(f"wait_until_gone({selector!r})", attempt, timeout)

    def wait_for_url(self, part, timeout=None):
        """Wait until the address contains `part`."""
        def attempt():
            if part not in self.url:
                raise ScriptError("the address did not change to that")
        self._until(f"wait_for_url({part!r})", attempt, timeout)

    @staticmethod
    def wait(seconds):
        """Pause. Prefer wait_for, which is faster and more reliable."""
        time.sleep(seconds)

    def ask_person(self, message="Do this step in the browser, then press Enter here: "):
        """Hand over to you, for example to sign in or to pass a robot check."""
        if self._headless:
            raise ScriptError("ask_person needs a visible window: remove headless=True.")
        input(message)

    # --- Pages and tabs -----------------------------------------------------------

    @property
    def url(self):
        return self._browser.remote.call("WebDriver:GetCurrentURL")["value"]

    @property
    def title(self):
        return self._browser.remote.call("WebDriver:GetTitle")["value"]

    def goto(self, url):
        """Open an address and wait for it to load."""
        self._browser.leave()
        self._browser.navigate(url)

    def back(self):
        self.goto("back")

    def forward(self):
        self.goto("forward")

    def reload(self):
        self.goto("reload")

    @property
    def tabs(self):
        """Names of the open tabs, oldest first."""
        return list(self._browser.list_tabs())

    def new_tab(self, url=None):
        """Open a tab, switch to it and return its name."""
        self._browser.new_tab(url)
        return self._browser.current

    def use_tab(self, name):
        """Switch to a tab, such as page.tabs[-1] after a link opened one."""
        self._browser.use(name)

    def close_tab(self):
        self._browser.close_tab(self._browser.current)

    @contextlib.contextmanager
    def frame(self, selector):
        """Work inside an iframe: `with page.frame("#payment"): page.fill(...)`"""
        remote = self._browser.remote
        self._until(f"frame({selector!r})", lambda: remote.call(
            "WebDriver:SwitchToFrame", {"element": self._element(selector)}))
        try:
            yield self
        finally:
            with contextlib.suppress(RemoteError, OSError):
                remote.call("WebDriver:SwitchToParentFrame")

    # --- Acting ---------------------------------------------------------------------

    def click(self, selector, timeout=None):
        """Click, and wait for the page it opens, if any."""
        self._until(f"click({selector!r})", lambda: self._browser.remote.call(
            "WebDriver:ElementClick", {"id": self._element(selector)}), timeout)

    def fill(self, selector, value):
        """Set a field in one go: text, a date, a list's option, or True/False for a box."""
        self._until(f"fill({selector!r})", lambda: self._browser.page(
            "fill", ref=self._find(selector), value=value if isinstance(value, (bool, list)) else str(value)))

    def type(self, selector, text):
        """Type key by key after what is already there, for fields that react to typing."""
        self._until(f"type({selector!r})", lambda: self._browser.remote.call(
            "WebDriver:ElementSendKeys", {"id": self._element(selector), "text": text.replace("\n", KEYS["enter"])}))

    def press(self, keys):
        """Press keys in the focused field, such as "Enter" or "ctrl+a Delete"."""
        actions = Browser.key_actions(keys)
        self._until(f"press({keys!r})", lambda: self._browser._perform("key", actions))

    def upload(self, selector, *files):
        """Choose files for a file field."""
        chosen = [Path(f).expanduser().resolve() for f in files]
        for file in chosen:
            if not file.is_file():
                raise ScriptError(f"upload({selector!r}): there is no file {file}")
        self._until(f"upload({selector!r})", lambda: self._browser.remote.call("WebDriver:ElementSendKeys", {
            "id": self._element(selector, hidden=True), "text": "\n".join(map(str, chosen))}))

    def dialog(self, accept=True, text=None):
        """Answer an alert, confirm or prompt. Returns its message."""
        def attempt():
            message = self._browser.open_dialog()
            if message is None:
                raise ScriptError("no dialog is open")
            return self._browser.dialog(accept, text)
        return self._until("dialog()", attempt)

    # --- Reading ----------------------------------------------------------------------

    def _look(self, name, selector, hidden=False):
        return self._until(f"{name}({selector!r})", lambda: self._browser.page("look", ref=self._find(selector, hidden)))

    def text(self, selector="body"):
        """Visible text of the first match."""
        return self._look("text", selector)["text"]

    def texts(self, selector):
        """Text of every visible match right now, as a list. Does not wait."""
        found = self._browser.page("locate", selector=selector)
        return [self._browser.page("look", ref=ref)["text"] for ref in found["refs"][:found["visible"]]]

    def value(self, selector):
        """What a field holds. True or False for a box."""
        return self._look("value", selector)["value"]

    def attribute(self, selector, name):
        """An attribute, or None. "href" and "src" come back as full addresses."""
        seen = self._look("attribute", selector, hidden=True)
        return (name in ("href", "src") and seen[name]) or seen["attributes"].get(name)

    def exists(self, selector):
        """True if something matching is visible right now. Does not wait."""
        return self._browser.page("locate", selector=selector)["visible"] > 0

    def js(self, code, *arguments):
        """Run JavaScript in the page: page.js("return args[0] + 1", 2)"""
        return self._browser.remote.js(code, arguments)

    def screenshot(self, path, full_page=False):
        """Save a PNG of the visible page, or all of it."""
        picture = self._browser.remote.call("WebDriver:TakeScreenshot", {"full": full_page, "hash": False})["value"]
        Path(path).expanduser().write_bytes(base64.b64decode(picture))

    # --- Cookies ------------------------------------------------------------------------

    def cookies(self):
        """The cookies of every site opened in this session, as a list of dicts.

        Those of embedded third parties are left out. Firefox keeps them apart for each
        site, and restoring them without that would let trackers follow you."""
        remote = self._browser.remote
        remote.context("chrome")
        try:
            own = remote.js("return Services.cookies.cookies.filter(c => !c.originAttributes.partitionKey)"
                            ".map(c => [c.host, c.path, c.name, c.value]);")
        finally:
            remote.context("content")
        return [c for c in self._browser.events.call("storage.getCookies", {})["cookies"]
                if [c["domain"], c["path"], c["name"], c["value"].get("value")] in own]

    def save_cookies(self, path):
        """Save the cookies to a file. Treat it like a password: it holds your sign-ins."""
        path, cookies = Path(path).expanduser(), self.cookies()
        temporary = path.with_name(path.name + ".new")
        temporary.unlink(missing_ok=True)
        # Readable by you only, from the moment it exists.
        with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
            json.dump(cookies, file, indent=1)
        temporary.replace(path)
        return len(cookies)

    def load_cookies(self, path):
        """Restore cookies saved earlier. Returns how many are still valid."""
        loaded = 0
        for cookie in json.loads(Path(path).expanduser().read_text("utf-8")):
            if cookie.get("expiry", time.time() + 1) <= time.time():
                continue
            wanted = ("name", "value", "domain", "path", "httpOnly", "secure", "sameSite", "expiry")
            self._browser.events.call("storage.setCookie", {"cookie": {k: cookie[k] for k in wanted if k in cookie}})
            loaded += 1
        return loaded

    def clear_cookies(self):
        self._browser.events.call("storage.deleteCookies", {})
