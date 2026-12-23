"""Minimal client for Marionette, Firefox's built-in remote-control protocol.

Used by the MCP server and the tests, never in a normal session: while it is on,
sites can see `navigator.webdriver === true`. That is Firefox being honest about
automation, and Passerby does not hide it.

Wire format: `<byte length>:<json>`. Requests are [0, id, command, params] and
replies are [1, id, error, result].
"""
import json
import socket
import time


class RemoteError(RuntimeError):
    """Firefox refused or failed a command. `kind` is its WebDriver error code."""

    def __init__(self, kind, message):
        super().__init__(message or kind)
        self.kind = kind


class Marionette:
    def __init__(self, port, timeout=60, capabilities=None):
        self._id = 0
        deadline = time.time() + timeout
        while True:
            try:
                self.sock = socket.create_connection(("127.0.0.1", port), timeout=90)
                self._recv()  # greeting
                break
            except OSError:
                if time.time() > deadline:
                    raise
                time.sleep(0.25)
        self.capabilities = self.call("WebDriver:NewSession", capabilities or {})["capabilities"]

    def _recv(self):
        head = b""
        while not head.endswith(b":"):
            chunk = self.sock.recv(1)
            if not chunk:
                raise OSError("Marionette closed the connection")
            head += chunk
        size, body = int(head[:-1]), b""
        while len(body) < size:
            chunk = self.sock.recv(size - len(body))
            if not chunk:
                raise OSError("Marionette closed the connection")
            body += chunk
        return json.loads(body)

    def call(self, command, params=None):
        self._id += 1
        data = json.dumps([0, self._id, command, params or {}]).encode()
        self.sock.sendall(str(len(data)).encode() + b":" + data)
        _, _, error, result = self._recv()
        if error:
            raise RemoteError(error.get("error"), error.get("message"))
        return result

    def go(self, url):
        self.call("WebDriver:Navigate", {"url": url})

    def context(self, name):
        """'content' runs scripts in the page, 'chrome' in the browser UI."""
        self.call("Marionette:SetContext", {"value": name})

    def js(self, script, args=(), sandbox=None):
        """Run an async function body and return its value.

        A named sandbox keeps its variables between calls, hidden from the page.
        """
        wrapped = (
            "const done = arguments[arguments.length - 1];"
            "(async (...args) => {" + script + "})(...[...arguments].slice(0, -1))"
            ".then(v => done({v}), e => done({e: String(e)}));"
        )
        out = self.call("WebDriver:ExecuteAsyncScript",
                        {"script": wrapped, "args": list(args), "newSandbox": False,
                         **({"sandbox": sandbox} if sandbox else {})})["value"]
        if "e" in out:
            raise RemoteError("javascript error", out["e"])
        return out.get("v")

    def screenshot(self):
        """Base64 PNG of the page, or of the whole window in chrome context."""
        return self.call("WebDriver:TakeScreenshot", {"full": False, "hash": False})["value"]

    def quit(self):
        try:
            self.call("Marionette:Quit", {"flags": ["eForceQuit"]})
        except (OSError, RuntimeError):
            pass
        self.sock.close()
