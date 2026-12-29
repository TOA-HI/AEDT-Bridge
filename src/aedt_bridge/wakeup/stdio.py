"""Small stdio transport for exclusively handed-off Codex App Server threads."""
from contextlib import contextmanager
import json
from pathlib import Path
from queue import Empty, Queue
import subprocess
from threading import Thread
import time

from ..errors import BridgeError


class _Connection:
    def __init__(self, process, timeout_s):
        self.process = process
        self.timeout_s = timeout_s
        self.messages = Queue()
        self.serial = 0
        self.reader = Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            for line in self.process.stdout:
                message = json.loads(line)
                if not isinstance(message, dict):
                    break
                if "id" in message:
                    self.messages.put(message)
        except (OSError, ValueError, RecursionError):
            pass
        finally:
            self.messages.put(None)

    def _write(self, body):
        self.process.stdin.write((json.dumps(body, allow_nan=False) + "\n").encode("utf-8"))
        self.process.stdin.flush()

    def initialize(self):
        self.call("initialize", {
            "clientInfo": {"name": "aedt_bridge", "title": "AEDT review", "version": "1"},
            "capabilities": {},
        })
        self._write({"method": "initialized", "params": {}})

    def call(self, method, params):
        self.serial += 1
        self._write({"id": self.serial, "method": method, "params": params})
        deadline = time.monotonic() + self.timeout_s
        while True:
            try:
                message = self.messages.get(timeout=max(0, deadline - time.monotonic()))
            except Empty:
                raise BridgeError("client_timeout", "The App Server did not answer in time") from None
            if message is None:
                raise BridgeError("client_disconnected", "The App Server connection ended")
            if "method" in message:
                # This transport cannot act on a request for approval, a credential or a tool.
                raise BridgeError("human_required", "The App Server needs an interactive client")
            if message.get("id") != self.serial or "error" in message or "result" not in message:
                raise BridgeError("client_error", "Unexpected or unsuccessful App Server response")
            return message["result"]


@contextmanager
def codex_stdio(executable, workspace, *, timeout_s=20):
    """Yield a lazy RPC callable for a dedicated thread whose prior owner exited.

    Prefer an existing owning host's RPC when available. This helper never
    connects to a desktop process or accepts a server-initiated request.
    """
    path, cwd = Path(executable), Path(workspace)
    if (not path.is_absolute() or not path.is_file() or not cwd.is_absolute() or not cwd.is_dir()
            or type(timeout_s) is not int or not 1 <= timeout_s <= 120):
        raise ValueError("Expected a trusted launcher, absolute working directory and bounded timeout")
    process = connection = None

    def call(method, params):
        nonlocal process, connection
        if method not in ("account/rateLimits/read", "thread/read", "thread/turns/list",
                          "thread/resume", "turn/start"):
            raise BridgeError("unsupported_command", "Unsupported review method")
        if connection is None:
            process = subprocess.Popen(
                [str(path), "app-server", "--stdio"], cwd=cwd, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
            connection = _Connection(process, timeout_s)
            connection.initialize()
        return connection.call(method, params)

    try:
        yield call
    finally:
        if process is not None:
            try:
                process.stdin.close()
            except OSError:
                pass
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                # Only the child launched by this context. Never touch AEDT or another app.
                process.terminate()
                process.wait(timeout=5)
            if connection is not None:
                connection.reader.join(timeout=2)
            process.stdout.close()
