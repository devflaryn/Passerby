"""Tests against a real Firefox window. Windows will open and close by themselves.

Classes are independent, so they can run side by side:
    python3 tests/run.py
"""
import base64
import http.server
import os
import re
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from browser import HERE, visit
from passerby import paths, profile as profiles, vpn

PROBE = (HERE / "probe.js").read_text("utf-8")
FONTS = ["Arial", "Helvetica Neue", "Menlo", "Segoe UI", "DejaVu Sans"]


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<!doctype html><title>Test site</title><p>Hello")

    def log_message(self, *_):
        pass


def fingerprint(browser, url):
    browser.go(url)
    return browser.js("window.__probeFonts = args[0];" + PROBE, [FONTS])


class WithSite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()


class TwoStrangers(WithSite):
    def test_sessions_look_like_different_ordinary_people(self):
        seen = []
        for region in ("de", "jp"):
            def use(browser, persona, _profile):
                return persona, fingerprint(browser, self.url)
            (persona, data), profile = visit(use, region)
            seen.append(data)
            self.assertEqual(data["timezone"], persona["timezone"])
            self.assertEqual(data["languages"], persona["languages"].replace(" ", ""))
            self.assertEqual(data["outer"], f"{persona['width']},{persona['height']}")
            self.assertEqual(data["dark"], persona["dark"])
            self.assertTrue(data["canvasStable"])
            self.assertFalse(data["gpc"])
            self.assertIn(data["cores"], (4, 8))  # rounded by Firefox
            for candidate in data["webrtc"]:      # no raw local address
                self.assertTrue(not candidate or ".local " in candidate, candidate)
            self.assertFalse(profile.exists(), "the profile must be deleted")
        first, second = seen
        self.assertNotEqual(first["canvasHash"], second["canvasHash"])
        # The honest parts must not vary: those are shared with similar computers.
        for same in ("userAgent", "platform", "glRenderer", "audioHash", "fonts", "screen", "cores"):
            self.assertEqual(first[same], second[same], same)


class LikeStock(WithSite):
    def test_page_area_matches_stock_firefox(self):
        """Our interface must not change anything a site can measure."""
        def use(browser, _persona, _profile):
            data = fingerprint(browser, self.url)
            outer, inner = (list(map(int, data[k].split(","))) for k in ("outer", "inner"))
            return {"gap": [o - i for o, i in zip(outer, inner)],
                    **{k: data[k] for k in ("userAgent", "fonts", "glRenderer", "audioHash", "dpr", "screen")}}
        ours, _ = visit(use)
        stock, _ = visit(use, extra={"toolkit.legacyUserProfileCustomizations.stylesheets": False})
        self.assertEqual(ours, stock)


class Memory(WithSite):
    def test_throwaway_forgets_and_kept_identity_remembers(self):
        def write(browser, persona, _profile):
            browser.go(self.url)
            browser.js("document.cookie='id=1; max-age=9999'; localStorage.id = 1;")
            return persona

        def read(browser, persona, _profile):
            browser.go(self.url)
            return persona, browser.js("return [document.cookie, localStorage.id ?? null];")

        visit(write)
        self.assertEqual(visit(read)[0][1], ["", None])
        before, _ = visit(write, "de", name="work")
        after, kept = visit(read, "jp", name="work")
        self.assertEqual(after, (before, ["id=1", "1"]))  # same person, still signed in
        self.assertTrue(kept.exists())


class Bookmarks(WithSite):
    def test_bookmarks_outlive_a_session(self):
        def add(browser, _persona, _profile):
            browser.context("chrome")
            browser.js("await PlacesUtils.bookmarks.insert({parentGuid: PlacesUtils.bookmarks.menuGuid,"
                       " url: 'https://example.com/kept', title: 'Kept'});")

        def find(browser, _persona, _profile):
            browser.context("chrome")
            return browser.js(
                "for (let i = 0; i < 40; i++) {"
                "  if (await PlacesUtils.bookmarks.fetch({url: 'https://example.com/kept'})) return true;"
                "  await new Promise(r => setTimeout(r, 250)); } return false;")

        visit(add)
        self.assertIn("example.com/kept", paths.BOOKMARKS.read_text("utf-8"))
        self.assertTrue(visit(find)[0])


class Setup(WithSite):
    def test_blocker_search_and_interface(self):
        def use(browser, _persona, _profile):
            browser.go(self.url)
            browser.context("chrome")
            return browser.js("""
                const { AddonManager } = ChromeUtils.importESModule("resource://gre/modules/AddonManager.sys.mjs");
                const { SearchService } = ChromeUtils.importESModule("moz-src:///toolkit/components/search/SearchService.sys.mjs");
                const doc = Services.wm.getMostRecentWindow("navigator:browser").document;
                const id = "uBlock0@raymondhill.net";
                let addon;
                for (let i = 0; i < 60 && !addon?.isActive; i++) {
                  addon = await AddonManager.getAddonByID(id);
                  await new Promise(r => setTimeout(r, 250));
                }
                const hue = doc.defaultView.getComputedStyle(doc.documentElement).getPropertyValue("--pb-hue");
                return {
                  blocker: Boolean(addon?.isActive),
                  search: (await SearchService.getDefault()).name,
                  strict: Services.prefs.getBoolPref("privacy.fingerprintingProtection"),
                  cookies: Services.prefs.getIntPref("network.cookie.cookieBehavior"),
                  styled: hue !== "",
                  missing: args[0].filter(s => !doc.querySelector(s)),
                };""", [["#sidebar-button", "#urlbar-container", ".urlbar-background", ".urlbar-input",
                         "#vertical-tabs .tab-background", "#vertical-tabs .tab-label", "#identity-box",
                         "#tabbrowser-tabpanels", "#tabbrowser-tabbox", "#navigator-toolbox"]])
        result, _ = visit(use)
        self.assertEqual(result, {"blocker": True, "search": "DuckDuckGo", "strict": True,
                                  "cookies": 5, "styled": True, "missing": []})


class SavedProfile(WithSite):
    def test_same_person_every_time(self):
        def look(browser, _persona, _profile):
            return fingerprint(browser, self.url)
        first, again = (visit(look, name="same")[0] for _ in range(2))
        # Firefox itself draws new noise for these two each time it starts.
        self.assertEqual({k for k in first if again[k] != first[k]} - {"canvasHash", "webrtc"}, set())


class ControlPage(WithSite):
    def test_saving_this_session_as_a_profile(self):
        def use(browser, persona, _profile):
            browser.context("chrome")
            home = browser.js("return Services.prefs.getStringPref('browser.startup.homepage');")
            browser.context("content")
            browser.go(self.url)
            browser.js("document.cookie='id=7; max-age=9999';")
            browser.go(home)
            text = browser.js("return document.body.innerText;")
            self.assertIn(persona["name"], text)
            self.assertIn("No saved profiles yet", text)
            browser.js("document.querySelector('#keep').value = 'kept'; document.querySelector('.save').submit();")
            for _ in range(20):
                time.sleep(0.25)
                try:
                    text = browser.js("return document.body.innerText;")
                except RuntimeError:
                    continue  # between pages
                if "Saved as kept" in text:
                    break
            self.assertIn("Saved as kept", text)
            return persona

        persona, folder = visit(use)
        self.assertFalse(folder.exists())

        def again(browser, persona, _profile):
            browser.go(self.url)
            return persona, browser.js("return document.cookie;")
        self.assertEqual(visit(again, name="kept")[0], (persona, "id=7"))


def home(browser):
    browser.context("chrome")
    address = browser.js("return Services.prefs.getStringPref('browser.startup.homepage');")
    browser.context("content")
    return address


def picture(browser, name):
    """Set PASSERBY_PICTURES to a folder to look at the pages the tests visit."""
    if os.environ.get("PASSERBY_PICTURES"):
        browser.context("chrome")
        Path(os.environ["PASSERBY_PICTURES"], name + ".png").write_bytes(base64.b64decode(browser.screenshot()))
        browser.context("content")


def press(browser, selector):
    browser.js(f"setTimeout(() => document.querySelector({selector!r}).click(), 50);")


def wait_for(browser, text):
    for _ in range(40):
        try:
            if text in browser.js("return document.body.innerText;"):
                return
        except RuntimeError:
            pass  # between pages
        time.sleep(0.25)
    raise AssertionError(f"{text!r} did not appear")


def open_tabs(browser):
    browser.context("chrome")
    try:
        return browser.js(
            "const w = Services.wm.getMostRecentWindow('navigator:browser');"
            "await w.SessionStore.promiseAllWindowsRestored;"
            "return Array.from(w.gBrowser.tabs, t => w.gBrowser.getBrowserForTab(t).currentURI.spec);")
    finally:
        browser.context("content")


class Chooser(WithSite):
    def test_choosing(self):
        def not_asked(browser, _persona, _profile):
            browser.go(home(browser))
            self.assertNotIn("browsing", browser.js("return document.querySelector('h1').innerText;"))
        visit(not_asked, ask=True)  # nothing saved yet
        owner, _ = visit(lambda _browser, persona, _profile: persona, name="work")

        def someone_new(browser, persona, _profile):
            browser.go(home(browser))
            self.assertIn("Who’s browsing?", browser.js("return document.body.innerText;"))
            picture(browser, "choose")
            press(browser, "[action=new] button")
            wait_for(browser, persona["name"])
            return persona["name"]
        name, folder = visit(someone_new, ask=True)
        self.assertNotEqual(name, owner["name"])
        self.assertFalse(folder.exists())

        def choose_work(browser, _persona, profile):
            browser.go(home(browser))
            press(browser, "[value=work]")
            return profile
        (throwaway, reached), folder = visit(
            choose_work, ask=True, then=[lambda _browser, persona, _profile: persona])
        self.assertEqual((reached, folder.name), (owner, "work"))
        self.assertFalse(throwaway.exists())


class Vpn(WithSite):
    """Uses a real volunteer server, so it needs the internet and some patience."""

    def test_traffic_uses_the_vpn_and_stops_when_it_drops(self):
        trace = "https://www.cloudflare.com/cdn-cgi/trace"
        with urllib.request.urlopen(urllib.request.Request(trace, headers={"User-Agent": "Mozilla/5.0"}), timeout=20) as reply:
            real = re.search(r"ip=(.+)", reply.read().decode())[1]
        tunnels, start = [], vpn.Tunnel.start
        self.addCleanup(setattr, vpn.Tunnel, "start", start)
        vpn.Tunnel.start = lambda tunnel: tunnels.append(tunnel) or start(tunnel)

        def use(browser, persona, _profile):
            browser.go(trace)
            text = browser.js("return document.body.innerText;")
            self.assertNotIn(real, text)
            self.assertIn("loc=" + persona["vpn"].upper(), text)
            data = fingerprint(browser, self.url)
            self.assertEqual(data["timezone"], persona["timezone"])
            self.assertFalse([c for c in data["webrtc"] if c], "WebRTC must reveal no address")
            # Cut the connection. Nothing may get out by another way.
            tunnels[0]._race = lambda _candidates: None
            tunnels[0]._process.kill()
            time.sleep(1)
            with self.assertRaises(RuntimeError):
                browser.go("https://example.com/?after")

        visit(use, vpn=next(iter(vpn.countries())))


class ChangeCountry(WithSite):
    """Also needs the internet: there and back again, as the same person."""

    def test_saved_profile_remembers_the_country(self):
        country = next(iter(vpn.countries()))

        def leave(browser, _persona, _profile):
            browser.context("chrome")
            browser.js("await PlacesUtils.bookmarks.insert({parentGuid: PlacesUtils.bookmarks.menuGuid,"
                       "url: 'https://example.com/kept', title: 'kept'});")
            browser.context("content")
            browser.go(home(browser) + "countries")
            press(browser, f"[value={country}]")
            wait_for(browser, "Connecting to")

        def look(browser, persona, _profile):
            browser.context("chrome")
            return persona["vpn"], browser.js(
                "let n = 0; await PlacesUtils.bookmarks.fetch({url: 'https://example.com/kept'}, () => n++); return n;")
        for name in ("work", None):
            steps, _ = visit(leave, name=name, then=[look])
            self.assertEqual(steps[1], (country, 1), name)
        self.assertEqual(visit(look, name="work")[0], (country, 1))

    def test_same_session_in_another_country(self):
        country = next(iter(vpn.countries()))
        trace = "https://www.cloudflare.com/cdn-cgi/trace"

        def leave(browser, persona, profile):
            browser.go(self.url)
            browser.js("document.cookie='id=7; max-age=9999'; document.cookie='short=1';")
            tab = browser.call("WebDriver:NewWindow", {"type": "tab"})["handle"]
            browser.call("WebDriver:SwitchToWindow", {"handle": tab, "focus": False})
            browser.context("chrome")
            browser.js("const { gBrowser } = Services.wm.getMostRecentWindow('navigator:browser');"
                       "gBrowser.selectedTab = gBrowser.tabs[gBrowser.tabs.length - 1];")
            browser.context("content")
            browser.go(home(browser))
            picture(browser, "home")
            browser.go(home(browser) + "countries")
            picture(browser, "countries")
            offered = browser.js("return document.querySelectorAll('.countries button').length;")
            self.assertEqual(offered, len(vpn.countries()) + 1)
            press(browser, f"[value={country}]")
            wait_for(browser, "Connecting to")
            picture(browser, "busy")
            return persona, profile

        def arrive(browser, persona, profile):
            wait_for(browser, "Now connected through")
            picture(browser, "arrived")
            tabs = open_tabs(browser)
            self.assertIn(self.url, tabs)
            self.assertEqual(tabs.count(home(browser)), 1)
            browser.go(trace)
            self.assertIn("loc=" + country.upper(), browser.js("return document.body.innerText;"))
            data = fingerprint(browser, self.url)
            self.assertEqual(data["timezone"], persona["timezone"])
            self.assertEqual(data["languages"], persona["languages"].replace(" ", ""))
            self.assertEqual(browser.js("return document.cookie;"), "id=7; short=1")
            browser.go(home(browser) + "countries")
            press(browser, "[value='']")
            return persona, profile

        def back(browser, persona, profile):
            browser.go(self.url)
            self.assertEqual(browser.js("return document.cookie;"), "id=7; short=1")
            browser.context("chrome")
            changed = browser.js("return args.filter(p => Services.prefs.prefHasUserValue(p));",
                                 [k for k in profiles.proxy_settings(0) if k != "network.proxy.type"])
            self.assertEqual(changed, [], "the VPN's settings must not linger")
            browser.context("content")
            return persona, profile

        steps, folder = visit(leave, then=[arrive, back])
        (first, one), (second, two), (third, three) = steps
        self.assertEqual(one, two)
        self.assertEqual(two, three)
        self.assertEqual(second["vpn"], country)
        self.assertEqual({**third, "vpn": None}, first)
        self.assertFalse(folder.exists())


if __name__ == "__main__":
    unittest.main()
