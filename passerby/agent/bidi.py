"""Listens to console messages and network activity through WebDriver BiDi.

BiDi runs over a WebSocket, so this holds a small client for one (RFC 6455).
"""
import base64
import collections
import json
import os
import socket
import struct
import threading
import urllib.parse

KEEP = 1000  # most recent entries of each kind


class Listener:
    def __init__(self, url):
        self.console, self.network = (collections.deque(maxlen=KEEP) for _ in range(2))
        self._by_id, self._replies, self._changed = {}, {}, threading.Condition()
        self._id, self._send_lock, self.closed = 0, threading.Lock(), False
        address = urllib.parse.urlparse(url)
        self._sock = socket.create_connection((address.hostname, address.port), timeout=15)
        key = base64.b64encode(os.urandom(16)).decode()
        self._sock.sendall((f"GET {address.path} HTTP/1.1\r\nHost: {address.netloc}\r\nUpgrade: websocket\r\n"
                            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        self._file = self._sock.makefile("rb")
        if b" 101 " not in self._file.readline():
            raise OSError("Firefox refused the event connection")
        while self._file.readline().strip():
            pass
        self._sock.settimeout(None)
        threading.Thread(target=self._listen, daemon=True).start()
        self.call("network.addDataCollector", {"dataTypes": ["response"], "maxEncodedDataSize": 2_000_000})
        self.call("session.subscribe", {"events": ["log.entryAdded", "network.beforeRequestSent",
                                                   "network.responseCompleted", "network.fetchError"]})

    def _frame(self, opcode, data):
        mask, size = os.urandom(4), len(data)
        head = bytes([0x80 | opcode])
        if size < 126:
            head += bytes([0x80 | size])
        elif size < 1 << 16:
            head += bytes([0x80 | 126]) + struct.pack(">H", size)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", size)
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        with self._send_lock:
            self._sock.sendall(head + mask + body)

    def _messages(self):
        parts = b""
        while True:
            first, second = self._file.read(2)
            size = second & 127
            if size > 125:
                size = int.from_bytes(self._file.read(2 if size == 126 else 8), "big")
            data, opcode = self._file.read(size), first & 15
            if opcode == 8:
                return
            if opcode == 9:
                self._frame(10, data)
            elif opcode in (0, 1):
                parts += data
                if first & 0x80:
                    yield json.loads(parts)
                    parts = b""

    def _listen(self):
        try:
            for message in self._messages():
                if message.get("type") == "event":
                    self._event(message["method"], message["params"])
                elif "id" in message:
                    with self._changed:
                        self._replies[message["id"]] = message
                        self._changed.notify_all()
        except (OSError, ValueError):
            pass
        with self._changed:
            self.closed = True
            self._changed.notify_all()

    def _event(self, method, data):
        if method == "log.entryAdded":
            trace = (data.get("stackTrace") or {}).get("callFrames") or [{}]
            self.console.append({
                "tab": data["source"].get("context"), "level": data.get("method") or data["level"],
                "text": data.get("text") or "", "where": f"{trace[0].get('url', '')}:{trace[0].get('lineNumber', 0) + 1}"})
            return
        request = data["request"]
        entry = self._by_id.get(request["request"])
        if not entry:
            if len(self.network) == KEEP:
                self._by_id.pop(self.network[0]["id"], None)
            entry = {"id": request["request"], "tab": data.get("context"), "method": request["method"],
                     "url": request["url"], "status": "pending"}
            self._by_id[entry["id"]] = entry
            self.network.append(entry)
        if method == "network.responseCompleted":
            entry["status"], entry["type"] = data["response"]["status"], data["response"].get("mimeType", "")
        elif method == "network.fetchError":
            entry["status"] = f"failed ({data.get('errorText', '')})"

    def call(self, method, params, timeout=15):
        self._id += 1
        number = self._id
        self._frame(1, json.dumps({"id": number, "method": method, "params": params}).encode())
        with self._changed:
            self._changed.wait_for(lambda: number in self._replies or self.closed, timeout)
            reply = self._replies.pop(number, None)
        if not reply or reply.get("type") == "error":
            raise RuntimeError((reply or {}).get("message", "Firefox did not reply"))
        return reply["result"]

    def body(self, request_id):
        value = self.call("network.getData", {"dataType": "response", "request": request_id})["bytes"]
        if value["type"] == "string":
            return value["value"]
        return base64.b64decode(value["value"]).decode("utf-8", "replace")

    def close(self):
        self._sock.close()
