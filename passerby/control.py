"""The start page, and the small local server behind its buttons.

Only the browser window it belongs to knows the address: it contains a random
token. Websites cannot read or guess it, and requests from them are refused.
"""
import html
import http.server
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

from . import paths, persona as personas, session, vpn

QUIT_LIMIT = 30  # seconds; a page asking about unsaved work can hold Firefox open


def _e(value):
    return html.escape(str(value), quote=True)


class Control:
    def __init__(self, persona, profile_name=None, tunnel=None, region="auto", ask=False):
        self.persona, self.profile_name, self.tunnel = persona, profile_name, tunnel
        self.region = region  # where the person is without a VPN
        self.asking = ask     # show the saved profiles first
        self.save_as = None   # name to keep this session under when it ends
        self.notice, self._shown = "", ("", 0)  # a message, and when it was first shown
        self.busy = ""        # what is happening, while a change is under way
        self.retry = None     # profile whose own country could not be reached
        self._change = self._process = self._connecting = None
        self._closed, self._lock = False, threading.Lock()
        self.token = secrets.token_urlsafe(24)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.url = f"{self.origin}/{self.token}/"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def running(self, process, persona, tunnel):
        """Firefox has started, for the first time or again after a change."""
        self._process, self.persona, self.tunnel, self.busy = process, persona, tunnel, ""

    def take_change(self):
        """After Firefox quit: the Change it quit for, or None if the person quit it."""
        with self._lock:
            change, self._change = self._change, None
            return change

    def close(self):
        with self._lock:
            self._closed = True
            if self._connecting:
                self._connecting.stop()
        self.server.shutdown()
        self.server.server_close()

    # --- Actions ---------------------------------------------------------------

    def open(self, form):
        """Start another browser window as someone else, and wait until it is up."""
        command = [sys.executable, "-m", "passerby", "open"]
        command += ["--profile", form["profile"]] if form.get("profile") else ["--new"]
        with tempfile.TemporaryFile("w+", encoding="utf-8") as output:
            process = subprocess.Popen(command, cwd=paths.ROOT, start_new_session=True,
                                       stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
            deadline = time.time() + 150
            while time.time() < deadline:
                ended = process.poll() is not None
                output.seek(0)
                said = output.read()
                if session.READY in said:
                    return ""
                if ended:
                    return said.strip().splitlines()[-1] if said.strip() else "The browser did not open."
                time.sleep(0.2)
        return "That is taking unusually long. It may still open."

    def save(self, form):
        name = form.get("name", "").strip()
        if self.profile_name or self.save_as:
            return "This session is already saved."
        problem = session.name_problem(name)
        if problem:
            return problem
        self.save_as = name
        return f"Saved as {name}. Cookies and sign-ins from this session will be kept."

    def new(self, form):
        """Answer to "Who's browsing?": nobody saved, so carry on as this new person."""
        self.asking, self.retry = False, None
        return ""

    def go(self, form):
        """Carry on in another country, or as a saved profile. The new connection is
        made first, so if it fails nothing has changed."""
        with self._lock:
            if self.busy:
                return ""
            name = form.get("profile")
            saved = session.saved_profiles()
            if name and not (self.asking and name in saved):
                return "That profile is not available."
            if name and session.in_use(paths.PROFILES / name):
                return f"The profile {name} is already open."
            persona = saved[name] if name else self.persona
            if "vpn" in form:
                country = form["vpn"] or None
                if country and country not in personas.regions():
                    return "That country is not available."
                if not name and country == persona.get("vpn"):
                    return "You’re already using that connection."
                persona = personas.relocate(persona, self.region, country)
            where = f"Connecting to {persona['place']}" if persona.get("vpn") else "Switching to your own connection"
            self.busy = where if "vpn" in form or persona.get("vpn") else f"Opening {name}"
        threading.Thread(target=self._go, args=(name, persona), daemon=True).start()
        return ""

    def _go(self, name, persona):
        tunnel = None
        try:
            time.sleep(1)  # let the browser show the progress page, which it later restores
            if persona.get("vpn"):
                tunnel = vpn.Tunnel(persona["vpn"])
                with self._lock:
                    self._connecting = tunnel
                    if self._closed:
                        return
                tunnel.start()
        except Exception as error:
            self._connecting, self.retry = None, name
            self.notice, self.busy = f"{error} Nothing has changed.", ""
            return
        with self._lock:
            self._connecting = None
            if self._closed:  # the person quit meanwhile
                return tunnel and tunnel.stop()
            self._change = session.Change(persona, tunnel, name)
            process = self._process
        self.notice = "" if name else (
            f"Now connected through {persona['place']}." if tunnel else "Now using your own connection.")
        session.ask_to_quit(process)
        try:
            process.wait(QUIT_LIMIT)
        except subprocess.TimeoutExpired:
            if self.take_change():
                if tunnel:
                    tunnel.stop()
                self.notice, self.busy = "A page kept the browser open, so nothing has changed. Close it and try again.", ""

    # --- Pages -----------------------------------------------------------------

    def _route(self):
        if not self.tunnel:
            return "Your own connection"
        return f"VPN in {self.persona['place']}" if self.tunnel.server else "VPN reconnecting"

    def _profiles(self):
        """The saved profiles as list items."""
        items = []
        for name, theirs in session.saved_profiles().items():
            detail = f"VPN in {theirs['place']}" if theirs.get("vpn") else theirs["place"]
            here = name == self.profile_name
            button = "<span>Open now</span>" if here or session.in_use(paths.PROFILES / name) else (
                f'<button name="profile" value="{_e(name)}">Open</button>')
            items.append(f'<li style="--hue:{personas.TINTS[theirs["tint"]]}"><b>{_e(name)}</b>'
                         f"<small>{_e(theirs['name'])}, {_e(detail)}</small>{button}</li>")
        return "".join(items) or "<li class=none>No saved profiles yet.</li>"

    def page(self):
        if self.busy:
            return self._render("busy", {"busy": self.busy})
        if self.asking:
            retry = "" if not self.retry else (
                f'<p><a class="button" href="countries?profile={_e(self.retry)}">'
                f"Choose another country for {_e(self.retry)}</a></p>")
            return self._render("choose", raw={"profiles": self._profiles(), "retry": retry})
        persona, current = self.persona, self.profile_name or self.save_as
        return self._render("home", {
            "intro": (f"You’re using the saved profile {current}. Websites meet the same person each time."
                      if self.profile_name else
                      f"This session will be kept as {current} when you quit." if current else
                      "This is who websites meet in this session. It disappears when you quit."),
            "place": persona["place"],
            "timezone": persona["timezone"] or "This computer’s",
            "languages": persona["languages"],
            "window": f"{persona['width']} × {persona['height']}",
            "route": self._route(),
        }, {"profiles": self._profiles(),
            "save": "" if current else (paths.UI / "save.html").read_text("utf-8")})

    def countries_page(self, profile=None):
        """Every country VPN Gate has a server in now. This is what downloads the list."""
        if profile not in session.saved_profiles() or not self.asking:
            profile = None
        now = None if profile else (self.persona.get("vpn") or "")
        try:
            found = sorted(vpn.countries().items(), key=lambda c: c[1][0])
            self.notice = self.notice or ("" if found else "VPN Gate has no servers right now.")
        except vpn.VpnError as error:
            found, self.notice = [], str(error)
        choices = [("", "Your own connection", "No VPN")] + [
            (code, name, f"{n} server{'s' if n > 1 else ''}") for code, (name, n) in found]
        buttons = "".join(
            f'<button name="vpn" value="{_e(code)}"{" disabled" if code == now else ""}><b>{_e(name)}</b>'
            f"<small>{'In use' if code == now else _e(detail)}</small></button>" for code, name, detail in choices)
        return self._render("countries", {"who": profile or self.profile_name or self.persona["name"]}, {
            "countries": buttons,
            "profile": f'<input type="hidden" name="profile" value="{_e(profile)}">' if profile else ""})

    def _render(self, view, values=None, raw=None):
        page = (paths.UI / "start.html").read_text("utf-8")
        raw = {"view": (paths.UI / f"{view}.html").read_text("utf-8"),
               "logo": (paths.UI / "icon/passerby.svg").read_text("utf-8"),
               "refresh": '<meta http-equiv="refresh" content="1">' if view == "busy" else "", **(raw or {})}
        values = {"name": self.persona["name"], "hue": personas.TINTS[self.persona["tint"]],
                  "notice": self.notice, **(values or {})}
        if view != "busy" and self.notice:
            # Firefox may load a restored page twice, so keep the message for a moment.
            self._shown = self._shown if self._shown[0] == self.notice else (self.notice, time.time())
            if time.time() - self._shown[1] > 3:
                self.notice, self._shown = "", ("", 0)
                values["notice"] = ""
        for key, value in raw.items():
            page = page.replace("{{{" + key + "}}}", value)
        for key, value in values.items():
            page = page.replace("{{" + key + "}}", _e(value))
        return page.encode("utf-8")

    def _handler(control):
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def _allowed(self):
                return (self.headers.get("Host") == control.origin[len("http://"):]
                        and self.headers.get("Origin") in (None, control.origin)
                        and secrets.compare_digest(self.path.split("/")[1].encode(), control.token.encode()))

            def _reply(self, status, body=b"", **headers):
                self.send_response(status)
                for name, value in {
                    "Content-Type": "text/html; charset=utf-8", "Content-Length": len(body),
                    "Cache-Control": "no-store", "Referrer-Policy": "same-origin",
                    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                    "form-action 'self' https://duckduckgo.com; frame-ancestors 'none'; base-uri 'none'",
                    **headers,
                }.items():
                    self.send_header(name, str(value))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if not self._allowed():
                    return self._reply(404)
                address = urllib.parse.urlparse(self.path)
                where = address.path.split("/", 2)[-1]
                if where == "countries":
                    form = dict(urllib.parse.parse_qsl(address.query))
                    return self._reply(200, control.countries_page(form.get("profile")))
                self._reply(200, control.page()) if not where else self._reply(404)

            def do_POST(self):
                action = {"open": control.open, "save": control.save, "go": control.go,
                          "new": control.new}.get(self.path.rpartition("/")[2])
                if not self._allowed() or not action or self.headers.get("Origin") != control.origin:
                    return self._reply(404)
                size = min(int(self.headers.get("Content-Length", 0)), 4096)
                form = dict(urllib.parse.parse_qsl(
                    self.rfile.read(size).decode("utf-8", "replace"), keep_blank_values=True))
                control.notice = action(form)
                self._reply(303, Location=control.url)

        return Handler
