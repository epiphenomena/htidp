"""Start and stop real hosts by the host profile (hosts/README.md)."""

from __future__ import annotations

import os
import secrets
import signal
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import httpx

from .spec import REPO

HOSTS = REPO / "hosts"
ACCOUNTS = ("alice", "bob", "carol")
READY_TIMEOUT = float(os.environ.get("HTIDP_SUITE_READY", "120"))  # the first start may build an env


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Host:
    """One running host: `hosts/<kind>/run` on a free port, with fresh data and three accounts."""

    def __init__(self, kind: str, label: str, dev: bool = True, logdir: Path | None = None,
                 env: dict | None = None):
        self.kind = kind
        self.env = dict(env or {})  # more of the profile's variables, e.g. the relay's (40, section 9)
        self.label = label  # e.g. "A" for Alice's host, for messages
        self.dev = dev
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.tokens = {name: secrets.token_urlsafe(18) for name in ACCOUNTS}
        self.data = tempfile.mkdtemp(prefix=f"htidp-suite-{kind}-")
        self.log = Path(logdir or self.data) / f"host-{label}-{kind}-{self.port}.log"
        self.proc: subprocess.Popen | None = None

    def start(self) -> "Host":
        run = HOSTS / self.kind / "run"
        if not os.access(run, os.X_OK):
            raise RuntimeError(f"{run} is missing or not executable")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HTIDP_")}
        env.pop("VIRTUAL_ENV", None)  # the suite's own environment is not the host's
        env.update({
            "PORT": str(self.port),
            "HTIDP_BASE_URL": self.base,
            "HTIDP_DATA": self.data,
            "HTIDP_ACCOUNTS": ",".join(f"{n}:{t}" for n, t in self.tokens.items()),
        })
        if self.dev:
            env["HTIDP_DEV"] = "1"
        env.update(self.env)
        self._logfile = open(self.log, "wb")
        # A session of its own, so that stopping it stops whatever `run` started under it.
        self.proc = subprocess.Popen([str(run)], env=env, stdout=self._logfile, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, start_new_session=True)
        deadline = time.monotonic() + READY_TIMEOUT
        while True:
            if self.proc.poll() is not None:
                raise RuntimeError(f"{self.kind} host exited with {self.proc.returncode}; log: {self.log}\n"
                                   + self.log.read_text(errors="replace")[-3000:])
            try:
                if httpx.get(self.base + "/healthz", timeout=1).status_code == 200:
                    return self
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                self.stop()
                raise RuntimeError(f"{self.kind} host not ready after {READY_TIMEOUT} s; log: {self.log}")
            time.sleep(0.1)

    def stop(self) -> None:
        if self.proc is None:
            return
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self.proc.wait(timeout=5)
        # Anything else left in the session.
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        self._logfile.close()
        self.proc = None

    def log_tail(self, n: int = 4000) -> str:
        try:
            return self.log.read_text(errors="replace")[-n:]
        except OSError:
            return ""

    def __repr__(self) -> str:
        return f"<{self.label}: {self.kind} at {self.base}>"
