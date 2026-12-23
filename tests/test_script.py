"""Tests the scripting library (passerby/script.py) in a headless browser."""
import functools
import http.server
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from browser import HERE
from passerby import paths, script, session

PAGE = """<!doctype html><title>Form</title>
<form action="/done"><label>Email <input id=email name=email></label>
<input type=password placeholder="Password" name=pw>
<label>Born <input type=date name=born></label><label><input type=checkbox name=news> News</label>
<select name=size aria-label=Size><option>Small<option>Large</select>
<input type=file id=file hidden><button>Sign in</button></form>
<ul><li>one<li>two<li hidden>three</ul><p>Sign in to go on</p><a href="/done?link">Go on</a>
<div id=slow></div><div id=busy>Loading</div><x-box></x-box><button id=ask onclick="this.textContent = confirm('Sure?')">Ask</button>
<iframe src="/frame"></iframe><iframe src="http://localhost:PORT/login"></iframe><button id=off disabled>Off</button><output id=keys></output>
<script>
email.onkeydown = e => { if (e.isTrusted) keys.textContent += e.key; };
setTimeout(() => { slow.innerHTML = '<button onclick="this.textContent=event.isTrusted">Late</button>'; busy.remove(); }, 1200);
document.querySelector('x-box').attachShadow({mode: 'open'}).innerHTML = '<label>Inner <input id=inner></label>';
</script>"""


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = {"/": PAGE.replace("PORT", str(self.server.server_port)), "/frame": "<label>Card <input id=card></label>"}.get(
            self.path, f"<title>Done</title><h1>Done</h1><pre>{self.path}</pre><i>{self.headers.get('Cookie')}</i>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        if self.path == "/login":
            self.send_header("Set-Cookie", "token=s3cret; HttpOnly; Max-Age=9999; SameSite=Lax")
            self.send_header("Set-Cookie", "short=1")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class Script(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=site.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{site.server_port}/"
        cls.addClassCleanup(site.server_close)
        cls.addClassCleanup(site.shutdown)
        # Hide the terms prompt with Firefox's test setting; nothing is accepted.
        hidden = {"termsofuse.bypassNotification": True, "browser.preonboarding.enabled": False}
        for patch in (mock.patch.object(session, "run", functools.partial(session.run, extra=hidden)),
                      mock.patch.object(paths, "load_state", lambda load=paths.load_state: {**load(), "terms_accepted": True})):
            patch.start()
            cls.addClassCleanup(patch.stop)
        cls.page = script.open_browser(headless=True)
        cls.addClassCleanup(cls.page.close)

    def setUp(self):
        self.page.goto(self.url)

    def test_a_form_from_start_to_finish(self):
        page = self.page
        page.fill("label=Email", "old")
        page.fill("label=email", "a+b@example.com")
        page.fill("label=Password", "p&ss")
        page.fill("[name=born]", "2001-02-03")
        page.fill("label=News", True)
        page.fill("label=Size", "Large")
        self.assertEqual([page.value(s) for s in ("#email", "label=News", "select")], ["a+b@example.com", True, "Large"])
        page.click("text=Sign in")  # the button, not the longer sentence
        page.wait_for_url("/done")
        self.assertIn("email=a%2Bb%40example.com&pw=p%26ss&born=2001-02-03&news=on&size=Large", page.text("pre"))
        page.back()
        self.assertEqual(page.title, "Form")

    def test_waits_for_what_is_not_there_yet(self):
        self.page.click("text=Late")
        self.assertEqual(self.page.text("#slow"), "true")  # a real click
        self.page.wait_until_gone("text=Loading")
        self.assertFalse(self.page.exists("text=Loading"))

    def test_typing_reading_and_everywhere(self):
        page = self.page
        page.type("#email", "ab")
        page.press("c Backspace")
        self.assertEqual((page.value("#email"), page.text("#keys")), ("ab", "abcBackspace"))
        page.fill("label=Inner", "deep")
        self.assertEqual(page.value("#inner"), "deep")
        with page.frame("iframe"):
            page.type("#card", "42")
            page.press("4")
            page.cookies()  # must not leave the frame
            self.assertEqual(page.value("label=Card"), "424")
        self.assertEqual(page.texts("li"), ["one", "two"])
        self.assertEqual(page.text("xpath=//li[2]"), "two")
        self.assertEqual(page.attribute("text=Go on", "href"), self.url + "done?link")
        self.assertEqual(page.js("return args[0] + 1;", 2), 3)
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder, "a.txt")
            file.write_text("x")
            page.upload("#file", file)
            self.assertEqual(page.js("return file.files[0].name;"), "a.txt")
            page.screenshot(Path(folder, "p.png"), full_page=True)
            self.assertEqual(Path(folder, "p.png").read_bytes()[:4], b"\x89PNG")

    def test_dialogs_and_tabs(self):
        page = self.page
        page.click("#ask")
        self.assertEqual(page.dialog(accept=False), "Sure?")
        self.assertEqual(page.text("#ask"), "false")
        first = page.tabs[0]
        page.new_tab(self.url + "done")
        self.assertEqual(page.title, "Done")
        page.close_tab()
        page.use_tab(first)
        self.assertEqual(page.title, "Form")

    def test_failures_say_what_and_where(self):
        self.page.timeout = 0.5
        self.addCleanup(setattr, self.page, "timeout", script.TIMEOUT)
        for action, message in ((lambda: self.page.click("#nope"), r"click\('#nope'\): nothing matches.*waited 0.5 s, at http"),
                                (lambda: self.page.click("#off"), "disabled"),
                                (lambda: self.page.fill("#file", "x"), "not visible"),
                                (lambda: self.page.fill("select", "Huge"), "Small, Large"),
                                (lambda: self.page.click("p["), "not a valid selector"),
                                (lambda: self.page.goto("file:///etc/passwd"), "Only http")):
            with self.assertRaisesRegex(script.ToolError, message):
                action()

    def test_cookies_can_be_saved_and_restored(self):
        page = self.page
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder, "cookies.json")
            page.wait(0.3)
            self.assertEqual(page.cookies(), [], "an embedded third party's cookies are not ours to save")
            page.goto(self.url + "login")
            self.assertEqual(page.save_cookies(file), 2)
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
            page.clear_cookies()
            self.assertEqual(page.cookies(), [])
            page.goto(self.url + "done")
            self.assertEqual(page.text("i"), "None")
            self.assertEqual(page.load_cookies(file), 2)
            page.reload()
            self.assertEqual(sorted(page.text("i").split("; ")), ["short=1", "token=s3cret"])
            before = page.cookies()
            self.assertTrue(next(c for c in before if c["name"] == "token")["httpOnly"])
            saved = json.loads(file.read_text())
            key = lambda c: c["name"]
            self.assertEqual([{**c, "size": 0} for c in sorted(before, key=key)], [{**c, "size": 0} for c in sorted(saved, key=key)])

    def test_profile_keeps_cookies_between_runs(self):
        with script.open_browser(profile="bot", headless=True) as page:
            page.goto(self.url + "login")
        with script.open_browser(profile="bot", headless=True) as page:
            page.goto(self.url + "done")
            self.assertEqual(page.text("i"), "token=s3cret")


class Command(unittest.TestCase):
    def run_script(self, text, *arguments):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "job.py").write_text(text)
            return subprocess.run([sys.executable, str(HERE.parent), "run", str(Path(folder, "job.py")), *arguments],
                                  capture_output=True, text=True, timeout=60, cwd="/")

    def test_run(self):
        done = self.run_script("import sys\nfrom passerby.script import ScriptError\nprint(sys.argv[1:])\nraise ScriptError('no luck')", "--a", "b")
        self.assertEqual((done.returncode, done.stdout, done.stderr), (1, "['--a', 'b']\n", "Stopped at line 4: no luck\n"))


if __name__ == "__main__":
    unittest.main()
