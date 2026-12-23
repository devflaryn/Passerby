"""Drives one Passerby window: the actions behind the MCP tools and script.py."""
import contextlib
import json
import os
import re
import signal
import socket
import threading
import time
from pathlib import Path

from .. import paths, session
from .bidi import Listener
from .marionette import Marionette, RemoteError

HERE = Path(__file__).resolve().parent
PAGE_JS = (HERE / "page.js").read_text("utf-8")
WINDOW_JS = (HERE / "window.js").read_text("utf-8")
OPEN_LIMIT = 150      # seconds to start Firefox, including the VPN
LOAD_LIMIT = 30       # seconds to wait for a page
ELEMENT = "element-6066-11e4-a52e-4f735466cecf"  # WebDriver's marker for an element

KEYS = {
    "backspace": "\ue003", "tab": "\ue004", "enter": "\ue006", "return": "\ue006", "shift": "\ue008",
    "ctrl": "\ue009", "control": "\ue009", "alt": "\ue00a", "option": "\ue00a", "escape": "\ue00c", "esc": "\ue00c",
    "space": " ", "pageup": "\ue00e", "page_up": "\ue00e", "pagedown": "\ue00f", "page_down": "\ue00f",
    "end": "\ue010", "home": "\ue011", "left": "\ue012", "arrowleft": "\ue012", "up": "\ue013", "arrowup": "\ue013",
    "right": "\ue014", "arrowright": "\ue014", "down": "\ue015", "arrowdown": "\ue015", "insert": "\ue016",
    "delete": "\ue017", "cmd": "\ue03d", "meta": "\ue03d", "command": "\ue03d", "win": "\ue03d", "windows": "\ue03d",
    **{f"f{n}": chr(0xe030 + n) for n in range(1, 13)},
}


class ToolError(Exception):
    """A problem the agent should read and can usually act on."""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Browser:
    """One controlled window, either started here or opened with `open --agent`."""

    def __init__(self, profile=None, vpn=None, region="auto", arguments=()):
        self.tabs = {}            # "t1" -> Firefox's window handle
        self._count = 0
        self._thread = None
        self._error = None
        self.attached = False
        ports = {"marionette": free_port(), "bidi": free_port()}
        opened, box = threading.Event(), {}

        def started(persona, folder):
            box.update(persona=persona, folder=folder)
            opened.set()

        def run():
            try:
                session.run(region, name=profile, vpn=vpn, agent=ports, started=started,
                            arguments=arguments)
            except Exception as error:
                self._error = error
            opened.set()

        self._thread = threading.Thread(target=run)
        self._thread.start()
        if not opened.wait(OPEN_LIMIT) or self._error or "persona" not in box:
            raise ToolError(f"The browser did not open: {self._error or 'it took too long'}")
        try:
            self._connect(ports, box["persona"])
        except Exception:
            self._stop(box["folder"])
            raise

    @classmethod
    def attach(cls):
        """Use a window the person opened with `open --agent`, or return None."""
        for folder in (paths.PROFILES, paths.SESSIONS):
            for info in folder.glob("*/agent.json") if folder.exists() else ():
                if not session.in_use(info.parent):
                    continue
                self = cls.__new__(cls)
                self.tabs, self._count, self._thread, self._error, self.attached = {}, 0, None, None, True
                try:
                    self._connect(json.loads(info.read_text("utf-8")),
                                  json.loads((info.parent / "persona.json").read_text("utf-8")), 5)
                    return self
                except (OSError, RemoteError):
                    continue  # another agent already has it
        return None

    def _connect(self, ports, persona, timeout=60):
        self.persona = persona
        self.remote = Marionette(ports["marionette"], timeout, {
            "webSocketUrl": True, "unhandledPromptBehavior": "ignore",
            "timeouts": {"pageLoad": LOAD_LIMIT * 1000, "script": 30000}})
        self.events = Listener(self.remote.capabilities["webSocketUrl"])
        self.current = None
        self.list_tabs()

    def _stop(self, folder):
        """End a Firefox that could not be controlled."""
        try:
            os.kill(int((folder / "passerby.pids").read_text("utf-8").split()[1]), signal.SIGTERM)
        except (OSError, IndexError):
            pass
        self._thread.join(30)

    @property
    def alive(self):
        return not self.events.closed

    def close(self):
        try:
            if self.attached:  # the person's own window: let go, do not close it
                self.remote.call("WebDriver:DeleteSession")
            else:
                self.remote.quit()
        except (OSError, RemoteError):
            pass
        self.events.close()
        if self._thread:
            self._thread.join(30)  # session.run deletes or saves the profile

    # --- Tabs -------------------------------------------------------------------

    def list_tabs(self):
        handles = self.remote.call("WebDriver:GetWindowHandles")
        self.tabs = {name: handle for name, handle in self.tabs.items() if handle in handles}
        for handle in handles:
            if handle not in self.tabs.values():
                self._count += 1
                self.tabs[f"t{self._count}"] = handle
        if self.current not in self.tabs and self.tabs:
            self.use(next(iter(self.tabs)))
        return self.tabs

    def use(self, tab=None):
        """Bring a tab to the front and point commands at its main page."""
        if tab and tab not in self.tabs:
            self.list_tabs()
        tab = tab or self.current
        if tab not in self.tabs:
            self.list_tabs()
            if tab and tab not in self.tabs:
                raise ToolError(f"There is no tab {tab}. Open tabs: {', '.join(self.tabs) or 'none'}")
        if tab != self.current:
            # Never ask Firefox to focus the window: it waits until that happens, which
            # is forever while the person is working in another app.
            self.remote.call("WebDriver:SwitchToWindow", {"handle": self.tabs[tab], "focus": False})
            self.window("select", handle=self.tabs[tab])
            self.current = tab
        self.remote.call("WebDriver:SwitchToFrame", {"id": None})
        return tab

    def new_tab(self, url=None):
        handle = self.remote.call("WebDriver:NewWindow", {"type": "tab", "focus": False})["handle"]
        self.list_tabs()
        self.use(next(name for name, h in self.tabs.items() if h == handle))
        return self.navigate(url) if url else self.where()

    def close_tab(self, tab):
        self.use(tab)
        if len(self.tabs) == 1:
            raise ToolError("This is the last tab. Use close_browser to finish.")
        self.remote.call("WebDriver:CloseWindow")
        self.current = None
        self.list_tabs()

    def describe_tabs(self):
        self.list_tabs()
        before, lines = self.current, []
        for handle_name in self.tabs:
            self.remote.call("WebDriver:SwitchToWindow", {"handle": self.tabs[handle_name], "focus": False})
            url = self.remote.call("WebDriver:GetCurrentURL")["value"]
            title = self.remote.call("WebDriver:GetTitle")["value"]
            lines.append(f"{handle_name}{' (current)' if handle_name == before else ''}: {title or 'Untitled'} — {url}")
        self.remote.call("WebDriver:SwitchToWindow", {"handle": self.tabs[before], "focus": False})
        return lines

    # --- Pages ------------------------------------------------------------------

    def where(self):
        info = self.page("size")
        if info["url"].startswith(("about:", "chrome:")):
            return f"{self.current}: blank tab ({info['width']}×{info['height']})"
        return f"{self.current}: {info['title'] or 'Untitled'} — {info['url']} ({info['width']}×{info['height']})"

    def navigate(self, url):
        if url in ("back", "forward", "reload"):
            action = {"back": "WebDriver:Back", "forward": "WebDriver:Forward", "reload": "WebDriver:Refresh"}[url]
            return self._load(action, {})
        if not re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I) or re.match(r"^[\w.-]+:\d+(/|$)", url):
            local = re.match(r"^(localhost|127\.|\[::1\])", url)
            url = f"{'http' if local else 'https'}://{url}"
        if not re.match(r"^(https?://|about:blank$)", url, re.I):
            raise ToolError("Only http and https addresses can be opened.")
        return self._load("WebDriver:Navigate", {"url": url})

    def _load(self, command, params):
        note = ""
        try:
            self.remote.call(command, params)
        except RemoteError as error:
            if error.kind != "timeout":
                if "about:neterror" in str(error):
                    reason = re.search(r"[?&]e=(\w+)", str(error))
                    raise ToolError(f"The page could not be reached ({reason[1] if reason else 'network error'}).")
                raise
            note = f"\nStill loading after {LOAD_LIMIT} seconds. You can use what has loaded."
        return self.where() + note

    def page(self, op, **arguments):
        """Run a page.js operation in the current frame."""
        return self.remote.js("const [op, a] = args;" + PAGE_JS, [op, arguments], sandbox="passerby")

    def window(self, op, **arguments):
        """Run a window.js operation in the browser's own window."""
        self.remote.context("chrome")
        try:
            return self.remote.js("const [op, a] = args;" + WINDOW_JS, [op, arguments], sandbox="system")
        finally:
            self.remote.context("content")

    def enter(self, ref):
        """Switch into the frame a ref belongs to. Returns the plain ref and the
        frame's position. "ref_3/ref_7" is ref_7 inside the iframe ref_3."""
        *frames, last = ref.split("/")
        x = y = 0
        for frame in frames:
            offset = self.page("frameOffset", ref=frame)
            x, y = x + offset["x"], y + offset["y"]
            self._go_into(frame)
        return last, x, y

    def leave(self):
        self.remote.call("WebDriver:SwitchToFrame", {"id": None})

    def read(self, only_active=False, depth=40, ref=None):
        """The page as indented text, with frames filled in where they appear."""
        prefix, root = "", None
        if ref:
            root, _, _ = self.enter(ref)
            prefix = ref[:-len(root)]
        try:
            return "\n".join(self._read(prefix, only_active, depth, root))
        finally:
            self.leave()

    def _read(self, prefix, only_active, depth, root=None):
        found = self.page("tree", onlyActive=only_active, depth=depth, root=root)
        lines = found["lines"]
        if prefix:
            lines = [line.replace("[ref_", f"[{prefix}ref_") for line in lines]
        for frame in reversed(found["frames"]):  # backwards, so line numbers stay right
            if prefix.count("/") >= 3:
                break
            try:
                self._go_into(frame["ref"])
            except RemoteError:
                continue
            try:
                inner = self._read(f"{prefix}{frame['ref']}/", only_active, depth)
            except RemoteError:
                inner = []
            self.remote.call("WebDriver:SwitchToParentFrame")
            indent = "  " * (frame["level"] + 1)
            lines[frame["line"] + 1:frame["line"] + 1] = [indent + line for line in inner]
        return lines

    def in_frame(self, ref, op, **arguments):
        last, _, _ = self.enter(ref)
        try:
            return self.page(op, ref=last, **arguments)
        finally:
            self.leave()

    def point(self, ref):
        # Scroll outer frames first, so the inner position is on screen.
        parts = ref.split("/")
        for i in range(1, len(parts)):
            self.in_frame("/".join(parts[:i]), "point")
        last, _, _ = self.enter(ref)
        try:
            spot = self.page("point", ref=last)
        finally:
            self.leave()
        _, x, y = self.enter(ref)
        self.leave()
        return {**spot, "x": spot["x"] + x, "y": spot["y"] + y}

    def screenshot(self, scale=1, region=None):
        scroll = self.remote.js("return [scrollX, scrollY];", sandbox="passerby")
        return self.window("capture", scale=scale, region=region, scrollX=scroll[0], scrollY=scroll[1])

    def evaluate(self, code):
        """Run code in the page. The value of an expression is returned."""
        script = """
            const code = args[0];
            let run;
            try { run = (0, eval)("(async () => (" + code + "\\n))"); }
            catch (e) { if (e.name !== "SyntaxError") throw e; run = (0, eval)("(async () => {" + code + "\\n})"); }
            const value = await run();
            if (value === undefined) return "undefined";
            try { return JSON.stringify(value, null, 1) ?? String(value); } catch { return String(value); }"""
        return self.remote.js(script, [code])

    # --- Input ------------------------------------------------------------------

    # Firefox delivers input only to the frame that commands point at. These two find
    # the right one first, and always return to the main page.

    @contextlib.contextmanager
    def _frame_under(self, x, y):
        """Point at the innermost frame at (x, y). Yields a converter to its positions,
        with the refs of the frames entered in `at.frames`."""
        left = top = 0
        frames = []
        try:
            for _ in range(5):
                frame = self.page("frameAt", x=x - left, y=y - top)
                if not frame:
                    break
                self._go_into(frame["ref"])
                frames.append(frame["ref"])
                left, top = left + frame["x"], top + frame["y"]

            def at(px, py):
                return {"x": round(px - left), "y": round(py - top)}
            at.frames = frames
            yield at
        finally:
            self._back_to_page()

    @contextlib.contextmanager
    def _focused_frame(self):
        try:
            for _ in range(5):
                frame = self.page("frameAt")
                if not frame:
                    break
                self._go_into(frame["ref"])
            yield
        finally:
            self._back_to_page()

    def _go_into(self, ref):
        self.remote.call("WebDriver:SwitchToFrame", {"element": self.page("element", ref=ref)[ELEMENT]})

    def _back_to_page(self):
        try:
            self.leave()
        except RemoteError:
            pass  # a dialog opened, or the tab closed: settle() and the next call cope

    def _perform(self, kind, actions):
        source = {"type": kind, "id": kind, "actions": actions}
        if kind == "pointer":
            source["parameters"] = {"pointerType": "mouse"}
        self.remote.call("WebDriver:PerformActions", {"actions": [source]})

    def settle(self, limit=5):
        """After input: let the page react, and wait for a navigation it began."""
        time.sleep(0.25)
        deadline = time.time() + limit
        while time.time() < deadline:
            try:
                if not self.window("loading") and self.remote.js(
                        "return document.readyState;", sandbox="passerby") != "loading":
                    return
            except RemoteError as error:
                if error.kind == "unexpected alert open":
                    return
                if error.kind == "no such window":  # the click closed its own tab
                    self.current = None
                    self.list_tabs()
                    return
            time.sleep(0.1)

    def _keys_held(self, modifiers):
        names = [m.strip().lower() for m in re.split(r"[+ ]", modifiers or "") if m.strip()]
        unknown = [n for n in names if n not in KEYS]
        if unknown:
            raise ToolError(f"Unknown key: {', '.join(unknown)}")
        return [KEYS[n] for n in names]

    def click(self, x, y, label="", button=0, count=1, modifiers=None):
        held = self._keys_held(modifiers)
        self.window("move", x=x, y=y, label=label)
        self.window("press")
        press = [{"type": "pointerDown", "button": button}, {"type": "pointerUp", "button": button}]
        with self._frame_under(x, y) as at:
            if held:
                self._perform("key", [{"type": "keyDown", "value": k} for k in held])
            try:
                self._perform("pointer", [{"type": "pointerMove", **at(x, y), "duration": 0}, *press * count])
            finally:
                if held:
                    self._perform("key", [{"type": "keyUp", "value": k} for k in held])
        self.settle()

    def hover(self, x, y, label=""):
        self.window("move", x=x, y=y, label=label)
        with self._frame_under(x, y) as at:
            self._perform("pointer", [{"type": "pointerMove", **at(x, y), "duration": 50}])
        time.sleep(0.2)

    def drag(self, start, end):
        path = [(start[0] + (end[0] - start[0]) * i / 10, start[1] + (end[1] - start[1]) * i / 10) for i in range(11)]
        self.window("move", x=start[0], y=start[1], label="Drag")
        with self._frame_under(*start) as at:
            self._perform("pointer", [{"type": "pointerMove", **at(*start), "duration": 0},
                                      {"type": "pointerDown", "button": 0}])
            self.window("move", x=end[0], y=end[1], label="Drag")
            self._perform("pointer", [*({"type": "pointerMove", **at(*p), "duration": 25} for p in path[1:]),
                                      {"type": "pointerUp", "button": 0}])
        self.settle()

    def scroll(self, x, y, dx, dy):
        self.window("move", x=x, y=y, label="Scroll")
        with self._frame_under(x, y) as at:
            self.page("expectScroll")
            self._perform("wheel", [{"type": "scroll", **at(x, y), "deltaX": dx, "deltaY": dy, "duration": 0}])
            if self.page("scrolled"):
                return True
            for ref in reversed(at.frames):
                self.remote.call("WebDriver:SwitchToParentFrame")
                if self.page("scrollAround", ref=ref, dx=dx, dy=dy):
                    return True
            return False

    def type(self, text):
        special = {"\n": KEYS["enter"], "\t": KEYS["tab"]}
        text = text.replace("\r\n", "\n")
        with self._focused_frame():
            for start in range(0, len(text), 200):  # in parts, to stay within timeouts
                self._perform("key", [{"type": kind, "value": special.get(c, c)}
                                      for c in text[start:start + 200] for kind in ("keyDown", "keyUp")])
        self.settle()

    def press(self, keys, repeat=1):
        """Space-separated keys or chords, such as "ctrl+a Delete"."""
        actions = self.key_actions(keys)
        with self._focused_frame():
            for _ in range(repeat):
                self._perform("key", actions)
        self.settle()

    @staticmethod
    def key_actions(keys):
        actions = []
        for chord in keys.split():
            names = chord.split("+") if len(chord) > 1 else [chord]
            values = []
            for name in names:
                if name.lower() in KEYS:
                    values.append(KEYS[name.lower()])
                elif len(name) == 1:
                    values.append(name)
                else:
                    raise ToolError(f"Unknown key: {name}")
            actions += [{"type": "keyDown", "value": v} for v in values]
            actions += [{"type": "keyUp", "value": v} for v in reversed(values)]
        return actions

    def upload(self, ref, files):
        missing = [f for f in files if not Path(f).is_file()]
        if missing:
            raise ToolError(f"No such file: {', '.join(missing)}")
        last, _, _ = self.enter(ref)
        try:
            self.remote.call("WebDriver:ElementSendKeys", {
                "id": self.page("element", ref=last)[ELEMENT],
                "text": "\n".join(str(Path(f).resolve()) for f in files)})
        finally:
            self.leave()

    def dialog(self, accept, text=None):
        message = self.remote.call("WebDriver:GetAlertText")["value"]
        if text is not None and accept:
            self.remote.call("WebDriver:SendAlertText", {"text": text})
        self.remote.call("WebDriver:AcceptAlert" if accept else "WebDriver:DismissAlert")
        return message

    def open_dialog(self):
        """Text of an open alert, confirm or prompt, or None."""
        try:
            return self.remote.call("WebDriver:GetAlertText")["value"]
        except RemoteError:
            return None

    def resize(self, width, height):
        self.remote.call("WebDriver:SetWindowRect", {"width": width, "height": height})

