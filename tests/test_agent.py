"""Tests the MCP tools against a deliberately awkward website."""
import base64
import functools
import http.server
import json
import re
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from browser import HERE
from passerby import paths, session
from passerby.agent import server

PAGE = """<!doctype html><title>Awkward shop</title><body style="margin:20px;font:16px sans-serif">
<h1>Awkward shop</h1><p>Some words to read.</p>
<label>Email <input id=email type=email></label>
<label><input id=news type=checkbox> Newsletter</label>
<select id=size aria-label=Size><option>Small</option><option>Large</option></select>
<textarea aria-label=Notes></textarea><input type=file id=file aria-label=Photo>
<button id=buy onclick="this.textContent='Bought '+(event.isTrusted?'for real':'by script')">Buy</button>
<button id=ask onclick="this.textContent=confirm('Really?')?'Yes':'No'">Ask</button>
<a href="/second" target=_blank>Pop out</a> <a href="/second">Go on</a>
<div style="position:relative;width:140px;height:30px"><button id=hidden>Under</button>
<div role=dialog aria-label=Overlay style="position:absolute;inset:0;background:#0003"></div></div>
<shop-card></shop-card>
<iframe src="http://localhost:PORT/frame" style="width:600px;height:80px;border:4px solid"></iframe>
<div style="height:3000px"></div><button id=deep onclick="this.textContent='Reached'">Deep</button>
<script>
customElements.define('shop-card', class extends HTMLElement { connectedCallback() {
  const root = this.attachShadow({mode:'open'}); root.innerHTML = '<button>In shadow</button>';
  root.firstChild.onclick = () => root.firstChild.textContent = 'Shadow clicked'; } });
console.log('hello', 42); console.error('went wrong'); fetch('/data.json');
</script>"""
FRAME = """<!doctype html><button onclick="this.textContent='Framed '+event.isTrusted">Inside frame</button>
<input aria-label="Framed field"><input type=file aria-label="Framed file" onchange="title=files[0].name">"""


class Shop(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        kind, body = "text/html", {
            "/": PAGE.replace("PORT", str(self.server.server_port)), "/frame": FRAME,
            "/second": "<title>Second</title><p>Second page"}.get(self.path, "not here")
        if self.path == "/data.json":
            kind, body = "application/json", '{"secret": "in the body"}'
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *_):
        pass


class Agent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = http.server.ThreadingHTTPServer(("0.0.0.0", 0), Shop)
        threading.Thread(target=cls.site.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.site.server_port}/"
        # Hide the terms prompt with Firefox's test setting; nothing is accepted.
        hidden = {"termsofuse.bypassNotification": True, "browser.preonboarding.enabled": False}
        cls.patches = [mock.patch.object(session, "run", functools.partial(session.run, extra=hidden)),
                       mock.patch.object(paths, "load_state", lambda load=paths.load_state: {**load(), "terms_accepted": True})]
        for patch in cls.patches:
            patch.start()
        cls.tools = server.Tools()
        cls.tools.call("open_browser", {})

    @classmethod
    def tearDownClass(cls):
        cls.tools.call("close_browser", {})
        cls.site.shutdown()
        cls.site.server_close()
        for patch in cls.patches:
            patch.stop()
        assert not list(paths.SESSIONS.iterdir()), "the throwaway session must be deleted"

    def setUp(self):
        self.use("navigate", url=self.url)

    def use(self, name, **arguments):
        return "\n".join(c.get("text", "") for c in self.tools.call(name, arguments))

    def ref(self, query):
        return re.search(r"\[(ref_[^\]]+)\]", self.use("find", query=query))[1]

    def test_reading(self):
        tree = self.use("read_page")
        for expected in ('heading "Awkward shop"', 'textbox "Email"', 'checkbox "Newsletter"', 'button "In shadow"',
                         'button "Inside frame"', 'text "Some words to read."', 'value="Small"'):
            self.assertIn(expected, tree)
        self.assertNotIn("text", self.use("read_page", filter="interactive").replace("textbox", ""))
        self.assertIn("Some words to read.", self.use("get_page_text"))
        self.assertIn("Nothing matches", self.use("find", query="unicorn"))

    def test_clicks_are_real_and_reach_everywhere(self):
        for query, after in (("button Buy", "Bought for real"), ("In shadow", "Shadow clicked"),
                             ("Inside frame", "Framed true"), ("Deep", "Reached")):
            self.use("computer", action="left_click", ref=self.ref(query))
            self.assertIn(after, self.use("read_page"))
        spot = self.tools.browser.point(self.ref("Framed true"))  # by position too
        self.use("computer", action="double_click", coordinate=[spot["x"], spot["y"]])
        self.assertIn("covered by dialog", self.use("computer", action="left_click", ref=self.ref("Under")))

    def test_forms_and_keys(self):
        email = self.ref("Email")
        self.use("computer", action="left_click", ref=email)
        self.use("computer", action="type", text="a.b+c@example.com")
        self.assertIn('value="a.b+c@example.com"', self.use("find", query="Email"))
        inner = self.ref("Framed field")
        self.use("computer", action="left_click", ref=inner)
        self.use("computer", action="type", text="over here")
        self.assertIn('value="over here"', self.use("find", query="Framed field"))
        self.use("computer", action="left_click", ref=email)
        select_all = "cmd+a" if sys.platform == "darwin" else "ctrl+a"
        self.use("computer", action="key", text=f"{select_all} Backspace")
        self.assertNotIn("value", self.use("find", query="Email"))
        self.use("form_input", ref=email, value="x@example.com")
        self.use("form_input", ref=self.ref("combobox Size"), value="Large")
        self.use("form_input", ref=self.ref("checkbox"), value=True)
        self.use("form_input", ref=self.ref("Notes"), value="two\nlines ü 🙂")
        self.assertEqual(json.loads(self.use("javascript", code="[email.value, size.value, news.checked, document.querySelector('textarea').value]")),
                         ["x@example.com", "Large", True, "two\nlines ü 🙂"])
        with self.assertRaisesRegex(server.ToolError, "Small, Large"):
            self.use("form_input", ref=self.ref("combobox Size"), value="Huge")

    def test_upload_and_dialog(self):
        with tempfile.NamedTemporaryFile(suffix=".txt") as file:
            self.use("file_upload", ref=self.ref("Photo"), paths=[file.name])
            self.assertEqual(self.use("javascript", code="file.files.length"), "1")
            self.use("file_upload", ref=self.ref("Framed file"), paths=[file.name])
        self.assertIn("Really?", self.use("computer", action="left_click", ref=self.ref("button Ask")))
        with self.assertRaisesRegex(server.ToolError, "handle_dialog"):
            self.use("read_page")
        self.use("handle_dialog", accept=True)
        self.assertIn('button "Yes"', self.use("read_page"))

    def test_tabs_and_navigation(self):
        said = self.use("computer", action="left_click", ref=self.ref("Pop out"))
        opened = re.search(r"opened tab (t\d+)", said)[1]
        self.assertIn("Second", self.use("tabs_select", tab=opened))
        self.use("tabs_close", tab=opened)
        self.assertNotIn(opened, self.use("tabs_list"))
        self.use("computer", action="left_click", ref=self.ref("Go on"))
        self.assertIn("/second", self.use("tabs_list"))  # at once: the click waited for it
        self.assertIn("Awkward", self.use("navigate", url="back"))
        for blocked in ("file:///etc/passwd", "about:config", "chrome://browser/content/", "javascript:alert(1)"):
            with self.assertRaises(server.ToolError):
                self.use("navigate", url=blocked)
        with self.assertRaisesRegex(server.ToolError, "could not be reached"):
            self.use("navigate", url="http://127.0.0.1:1/")

    def test_console_and_network(self):
        self.use("computer", action="wait", duration=0.5)
        self.assertIn("hello 42", self.use("read_console"))
        self.assertNotIn("hello", self.use("read_console", only_errors=True))
        line = self.use("read_network", pattern="data.json").splitlines()[-1]
        self.assertIn("GET 200", line)
        self.assertIn("in the body", self.use("read_network", request_id=line.split(":")[0]))

    def test_pictures_scrolling_and_cursor(self):
        picture = self.tools.call("computer", {"action": "screenshot"})[0]
        size = struct.unpack(">II", base64.b64decode(picture["data"])[16:24])
        self.assertEqual(list(size), json.loads(self.use("javascript", code="[innerWidth, innerHeight]")))
        self.assertEqual(self.use("javascript", code="document.hidden"), "false")  # even when covered
        self.use("computer", action="scroll", scroll_direction="down", scroll_amount=5)
        self.assertGreater(float(self.use("javascript", code="scrollY")), 100)
        self.assertIn("Nothing moved", self.use("computer", action="scroll", scroll_direction="right"))
        zoom = self.tools.call("computer", {"action": "zoom", "region": [0, 0, 300, 100]})[0]
        self.assertEqual(struct.unpack(">II", base64.b64decode(zoom["data"])[16:24]), (1200, 400))
        # The person sees the cursor. The page has no trace of it.
        self.assertEqual(self.use("javascript", code="document.documentElement.outerHTML.includes('passerby')"), "false")
        remote = self.tools.browser.remote
        remote.context("chrome")
        self.assertEqual(remote.js("return Services.wm.getMostRecentWindow('navigator:browser').document"
                                   ".getElementById('passerby-cursor').style.opacity;"), "1")
        remote.context("content")

    def test_scrolling_over_a_frame_scrolls_the_page(self):
        spot = self.tools.browser.point(self.ref("Inside frame"))
        self.use("javascript", code="scrollTo(0, 0)")
        self.assertIn("Scrolled", self.use("computer", action="scroll", scroll_amount=1, coordinate=[spot["x"], spot["y"]]))
        self.assertGreater(float(self.use("javascript", code="scrollY")), 50)

    def test_batch_stops_at_the_first_failure(self):
        said = self.use("browser_batch", actions=[
            {"name": "find", "input": {"query": "Buy"}}, {"name": "computer", "input": {"action": "left_click", "ref": "ref_9999"}},
            {"name": "tabs_list"}])
        self.assertIn("ref_9999 is no longer on the page", said)
        self.assertIn("with 1 left", said)

    def test_saved_profiles_need_permission(self):
        with self.assertRaisesRegex(server.ToolError, "already open"):
            self.use("open_browser", profile="work")
        with self.assertRaisesRegex(server.ToolError, "--allow-profile work"):
            server.Tools().call("open_browser", {"profile": "work"})


class Protocol(unittest.TestCase):
    def test_conversation(self):
        sent = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "nope"}},
                {"jsonrpc": "2.0", "id": 4, "method": "nope"}]
        done = subprocess.run([sys.executable, str(HERE.parent), "mcp"], capture_output=True, text=True, timeout=30, cwd="/",
                              input="\n".join(map(json.dumps, sent)) + "\nnot json\n", env={"PASSERBY_DATA": str(paths.DATA), "PATH": ""})
        replies = [json.loads(line) for line in done.stdout.splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2, 3, 4, None])
        self.assertEqual({t["name"] for t in replies[1]["result"]["tools"]}, set(server.TOOLS))
        self.assertTrue(replies[2]["result"]["isError"])
        self.assertEqual((replies[3]["error"]["code"], replies[4]["error"]["code"]), (-32601, -32700))


if __name__ == "__main__":
    unittest.main()
