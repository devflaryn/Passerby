"""Connects one browser session to a VPN Gate server.

VPN Gate (https://www.vpngate.net) is a free project of the University of Tsukuba.
Volunteers run the servers, which come and go, so several are tried at once and a
lost connection is replaced while the browser stays open. During the gap pages fail
to load; nothing falls back to the direct connection (see profile.proxy_settings).
"""
import base64
import csv
import json
import socket
import subprocess
import threading
import time

from . import paths, persona, runtime

LIST_URL = "https://www.vpngate.net/api/iphone/"
FRESH_FOR = 30 * 60   # seconds a server list stays useful
AT_ONCE = 4           # servers tried at the same time
TRY_FOR = 45          # seconds before giving up on a country


class VpnError(ValueError):
    """A problem to show to the person as it is."""


def _download_servers():
    with runtime._open(LIST_URL) as response:
        text = response.read().decode("utf-8", "replace")
    lines = [line for line in text.splitlines() if not line.startswith("*")]
    servers = []
    for row in csv.DictReader([lines[0].lstrip("#"), *lines[1:]]):
        try:
            servers.append({
                "host": row["HostName"] + ".opengw.net",
                "ip": row["IP"],
                "country": row["CountryShort"].lower(),
                "score": int(row["Score"]),
                "config": base64.b64decode(row["OpenVPN_ConfigData_Base64"]).decode("utf-8", "replace"),
            })
        except (KeyError, TypeError, ValueError):
            continue  # a damaged line
    if not servers:
        raise VpnError("VPN Gate returned an empty server list. Try again in a few minutes.")
    paths.SERVERS.write_text(json.dumps({"time": time.time(), "servers": servers}), "utf-8")
    return servers


def _saved_list():
    try:
        return json.loads(paths.SERVERS.read_text("utf-8"))
    except (FileNotFoundError, ValueError):
        return {"time": 0, "servers": []}


def servers(refresh=False):
    saved = _saved_list()
    if not refresh and time.time() - saved["time"] < FRESH_FOR:
        return saved["servers"]
    try:
        return _download_servers()
    except OSError as error:
        if saved["servers"]:
            return saved["servers"]  # the site is sometimes blocked: old servers may still work
        raise VpnError(f"Could not get VPN Gate's server list: {error}") from error


def countries(online=True):
    """{code: (name, number of servers)}. With online=False, only what is already known."""
    known, counts = persona.regions(), {}
    for server in servers() if online else _saved_list()["servers"]:
        if server["country"] in known:
            counts[server["country"]] = counts.get(server["country"], 0) + 1
    return {code: (known[code]["name"], n) for code, n in sorted(counts.items(), key=lambda c: -c[1])}


def works(port):
    """True if a site can be reached by name through the tunnel."""
    host = b"example.com"
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=12) as s:
            s.sendall(b"\5\1\0")
            if s.recv(2) != b"\5\0":
                return False
            s.sendall(b"\5\1\0\3" + bytes([len(host)]) + host + (443).to_bytes(2, "big"))
            return s.recv(10)[1:2] == b"\0"
    except OSError:
        return False


class Tunnel:
    """A supervised connection to one country, on one local port."""

    def __init__(self, country):
        self.country = country
        self.port = 0
        self.server = None    # address in use, or None while reconnecting
        self._process = None
        self._stopping = threading.Event()

    def _connect(self, server, winner, port):
        """Try one server. The first to succeed becomes winner["process"]."""
        process = subprocess.Popen(
            [str(runtime.tunnel_binary()), server["host"], str(port)], text=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            process.stdin.write(server["config"] + "\nEND\n")
            process.stdin.flush()
            line = process.stdout.readline()  # ends by itself if connecting fails
            if line.startswith("ready ") and works(int(line.split()[1])):
                with winner["lock"]:
                    if "process" not in winner and not self._stopping.is_set():
                        winner.update(process=process, port=int(line.split()[1]), server=server)
                        return
        except OSError:
            pass
        process.kill()
        process.wait()

    def _race(self, candidates):
        """Connect to whichever candidate answers first."""
        winner, queue, threads = {"lock": threading.Lock()}, list(candidates), []
        deadline = time.time() + TRY_FOR
        while "process" not in winner and time.time() < deadline and not self._stopping.is_set():
            threads = [t for t in threads if t.is_alive()]
            while queue and len(threads) < AT_ONCE:
                thread = threading.Thread(target=self._connect, args=(queue.pop(0), winner, 0), daemon=True)
                thread.start()
                threads.append(thread)
            if not threads:
                break
            time.sleep(0.05)
        with winner["lock"]:
            if "process" not in winner:
                winner["process"] = None  # late finishers must stop
                return None
        return winner

    def _candidates(self, refresh=False):
        found = [s for s in servers(refresh) if s["country"] == self.country]
        return sorted(found, key=lambda s: -s["score"])

    def start(self):
        runtime.build_tunnel()
        name = persona.regions().get(self.country, {}).get("name", self.country)
        candidates = self._candidates()
        if not candidates:
            raise VpnError(f"VPN Gate has no servers in {name} right now.")
        winner = self._race(candidates) or self._race(self._candidates(refresh=True))
        if self._stopping.is_set():
            if winner:
                winner["process"].kill()
            raise VpnError("Stopped.")
        if not winner:
            raise VpnError(f"No VPN Gate server in {name} accepted a connection. "
                           "Try again, or choose another country.")
        # The browser talks to this port for the whole session. Servers behind it
        # may change, so a small relay stands in front of them.
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.port = self._listener.getsockname()[1]
        self._use(winner)
        threading.Thread(target=self._accept, daemon=True).start()
        threading.Thread(target=self._supervise, daemon=True).start()
        return self

    def _use(self, winner):
        self._process, self._target = winner["process"], winner["port"]
        self.server = winner["server"]["ip"]

    def _supervise(self):
        while not self._stopping.is_set():
            self._process.wait()
            self.server = None
            pause = 1
            while not self._stopping.is_set():
                try:
                    winner = self._race(self._candidates())
                except ValueError:
                    winner = None
                if winner:
                    self._use(winner)
                    break
                self._stopping.wait(pause)
                pause = min(pause * 2, 60)

    def _accept(self):
        while True:
            try:
                client, _ = self._listener.accept()
            except OSError:
                return  # stopped
            if self.server is None:
                client.close()  # disconnected: refuse, never go around
                continue
            try:
                upstream = socket.create_connection(("127.0.0.1", self._target), timeout=5)
                upstream.settimeout(None)
            except OSError:
                client.close()
                continue
            for a, b in ((client, upstream), (upstream, client)):
                threading.Thread(target=_pipe, args=(a, b), daemon=True).start()

    def stop(self):
        self._stopping.set()
        if self.port:
            self._listener.close()
        if self._process:
            self._process.kill()
            self._process.wait()


def _pipe(source, target):
    try:
        while data := source.recv(65536):
            target.sendall(data)
        target.shutdown(socket.SHUT_WR)
    except OSError:
        for side in (source, target):
            try:
                side.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
