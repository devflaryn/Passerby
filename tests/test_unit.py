"""Fast tests that need neither Firefox nor a network."""
import hashlib
import time
import json
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from passerby import cli, control, paths, persona, profile, runtime, session, vpn  # noqa: E402

DEAD_PID = 2 ** 22 + 12345  # above the usual process id limits


class Isolated(unittest.TestCase):
    """Points every data path at a temporary folder."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name).resolve()
        for name in ("DATA", "RUNTIME", "SESSIONS", "PROFILES", "HOME", "UBLOCK", "BOOKMARKS", "STATE"):
            value = self.data if name == "DATA" else self.data / getattr(paths, name).name
            patch = mock.patch.object(paths, name, value)
            patch.start()
            self.addCleanup(patch.stop)


class Personas(unittest.TestCase):
    def test_every_region_is_usable(self):
        for key, region in persona.regions().items():
            for zone in region["timezones"]:
                ZoneInfo(zone)
            for languages in region["languages"]:
                # Dates follow the English build, so English has to come first.
                self.assertTrue(languages.startswith("en-US, en"), key)
            self.assertIn(persona.create(key)["timezone"], region["timezones"])

    def test_auto_keeps_the_real_timezone(self):
        self.assertIsNone(persona.create("auto")["timezone"])

    def test_personas_vary(self):
        made = [persona.create("us") for _ in range(50)]
        self.assertGreater(len({(p["width"], p["height"]) for p in made}), 40)
        self.assertEqual({p["dark"] for p in made}, {True, False})


class Profiles(Isolated):
    def test_vpn_settings_never_allow_a_direct_connection(self):
        profile.write(self.data / "p", persona.create(vpn="jp"), proxy=4321)
        text = (self.data / "p/user.js").read_text("utf-8")
        for line in ('"network.proxy.type", 1', '"network.proxy.socks_port", 4321', '"network.proxy.socks_remote_dns", true',
                     '"network.proxy.failover_direct", false', '"network.proxy.allow_bypass", false',
                     '"media.peerconnection.ice.proxy_only", true'):
            self.assertIn(line, text)


class ControlPage(Isolated):
    def request(self, url, data=None, **headers):
        request = urllib.request.Request(url, data, headers)
        try:
            with urllib.request.urlopen(request, timeout=5) as reply:
                return reply.status, reply.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, ""

    def test_page_and_access(self):
        page = control.Control(persona.create("de"))
        self.addCleanup(page.close)
        status, text = self.request(page.url)
        self.assertEqual(status, 200)
        self.assertNotIn("{{", text)
        self.assertEqual(self.request(page.origin + "/guess/")[0], 404)
        self.assertEqual(self.request(page.url, Host="evil.example")[0], 404)
        # A website that somehow learned the address still cannot press the buttons.
        self.assertEqual(self.request(page.url + "save", b"name=x", Origin="https://evil.example")[0], 404)
        self.assertEqual(self.request(page.url + "save", b"name=x")[0], 404)
        self.assertIsNone(page.save_as)
        self.assertEqual(self.request(page.url + "save", b"name=../x", Origin=page.origin)[0], 200)
        self.assertIsNone(page.save_as)
        self.assertEqual(self.request(page.url + "save", b"name=work", Origin=page.origin)[0], 200)
        self.assertEqual(page.save_as, "work")


class Moving(Isolated):
    def wait(self, page):
        for _ in range(60):
            if not page.busy:
                return
            time.sleep(0.05)
        self.fail("still busy")

    def test_same_person_in_another_country(self):
        before = persona.create("de")
        after = persona.relocate(before, vpn="jp")
        self.assertEqual((after["vpn"], after["timezone"]), ("jp", "Asia/Tokyo"))
        for kept in ("name", "tint", "dark", "width", "height"):
            self.assertEqual(before[kept], after[kept])
        self.assertIsNone(persona.relocate(after)["vpn"])

    def test_failed_connection_changes_nothing(self):
        def fail(_tunnel):
            raise vpn.VpnError("No server answered.")
        page = control.Control(persona.create())
        self.addCleanup(page.close)
        with mock.patch.object(vpn.Tunnel, "start", fail), mock.patch.object(session, "ask_to_quit") as quit:
            page.go({"vpn": "jp"})
            self.assertIn("Connecting to Japan", page.page().decode())
            self.wait(page)
        quit.assert_not_called()
        self.assertIsNone(page.take_change())
        self.assertIn("No server answered. Nothing has changed.", page.page().decode())

    def test_only_the_chooser_can_switch_to_a_profile(self):
        folder = paths.PROFILES / "work"
        folder.mkdir(parents=True)
        (folder / "persona.json").write_text(json.dumps(persona.create()), "utf-8")
        page = control.Control(persona.create())
        self.addCleanup(page.close)
        self.assertIn("not available", page.go({"profile": "work"}))
        self.assertIn("not available", page.go({"vpn": "../x"}))

    def test_vpn_settings_do_not_linger(self):
        folder = self.data / "p"
        folder.mkdir()
        (folder / "prefs.js").write_text('user_pref("network.proxy.socks_port", 1);\nuser_pref("a", 1);\n', "utf-8")
        profile.write(folder, persona.create())
        self.assertEqual((folder / "prefs.js").read_text("utf-8"), 'user_pref("a", 1);\n')


class Vpn(Isolated):
    def test_disconnected_tunnel_refuses_instead_of_going_direct(self):
        tunnel = vpn.Tunnel("jp")
        tunnel._listener = socket.create_server(("127.0.0.1", 0))
        tunnel.port = tunnel._listener.getsockname()[1]
        threading.Thread(target=tunnel._accept, daemon=True).start()
        self.addCleanup(tunnel.stop)
        self.assertFalse(vpn.works(tunnel.port))


class Downloads(Isolated):
    def test_names_for_each_system(self):
        name = runtime.release_file
        self.assertEqual(name("1.0", "darwin", "arm64"), "mac/en-US/Firefox 1.0.dmg")
        self.assertEqual(name("1.0", "win32", "AMD64"), "win64/en-US/Firefox Setup 1.0.exe")
        self.assertEqual(name("1.0", "win32", "ARM64"), "win64-aarch64/en-US/Firefox Setup 1.0.exe")
        self.assertEqual(name("1.0", "linux", "x86_64"), "linux-x86_64/en-US/firefox-1.0.tar.xz")
        self.assertEqual(name("1.0", "linux", "aarch64"), "linux-aarch64/en-US/firefox-1.0.tar.xz")

    def test_wrong_checksum_is_refused_and_deleted(self):
        source, target = self.data / "source", self.data / "target"
        source.write_bytes(b"tampered")
        with self.assertRaises(RuntimeError):
            runtime._download(source.as_uri(), target, "0" * 64)
        self.assertFalse(target.exists())
        runtime._download(source.as_uri(), target, hashlib.sha256(b"tampered").hexdigest())
        self.assertTrue(target.exists())


class CleanUp(Isolated):
    def make(self, folder, name, pids):
        (folder / name).mkdir(parents=True)
        (folder / name / "passerby.pids").write_text(pids)
        return folder / name

    def test_only_dead_throwaway_sessions_are_deleted(self):
        import os
        dead = self.make(paths.SESSIONS, "dead", f"{DEAD_PID}")
        live = self.make(paths.SESSIONS, "live", f"{DEAD_PID} {os.getpid()}")
        kept = self.make(paths.PROFILES, "kept", f"{DEAD_PID}")
        self.assertFalse(session.clean_leftovers())
        self.assertEqual((dead.exists(), live.exists(), kept.exists()), (False, True, True))

    def test_bookmarks_from_two_sessions_are_both_kept(self):
        paths.BOOKMARKS.write_bytes(b"old")
        for text in (b"first", b"second"):
            exported = self.data / "export.html"
            exported.write_bytes(text)
            session._save_bookmarks(exported, b"old")
        saved = {p.read_bytes() for p in self.data.glob("bookmarks*.html")}
        self.assertEqual(saved, {b"old", b"first", b"second"})

    def test_losing_every_bookmark_keeps_a_dated_copy(self):
        link = b'<A HREF="https://example.com/">x</A>'
        paths.BOOKMARKS.write_bytes(link)
        exported = self.data / "export.html"
        exported.write_bytes(b"")
        session._save_bookmarks(exported, link)
        self.assertIn(link, [p.read_bytes() for p in self.data.glob("bookmarks-*.html")])


class Commands(Isolated):
    def test_terms_are_only_recorded_after_a_yes(self):
        paths.save_state(firefox="1.0")
        with mock.patch("builtins.print"):
            for answer, recorded in (("", False), ("n", False), ("y", True)):
                with mock.patch("builtins.input", return_value=answer):
                    cli.setup()
                self.assertEqual(paths.load_state()["terms_accepted"], recorded)

    def test_identity_names_cannot_escape_the_folder(self):
        paths.save_state(firefox="1.0")
        with mock.patch.object(runtime, "write_policies"), self.assertRaises(ValueError):
            session.run("auto", name="../../etc")

    def test_policies_are_written_only_when_they_change(self):
        # macOS forbids changing an app that has already run.
        target = self.data / "distribution/policies.json"
        with mock.patch.object(runtime, "policies_path", return_value=target):
            runtime.write_policies("1.0", True)
            with mock.patch.object(Path, "write_text", side_effect=PermissionError):
                runtime.write_policies("1.0", True)
                with mock.patch.object(sys, "platform", "darwin"), \
                        self.assertRaisesRegex(RuntimeError, "App Management"):
                    runtime.write_policies("1.0", False)


if __name__ == "__main__":
    unittest.main()
