#!/usr/bin/env python3
"""Tests of `hooks/service_start.py`: restarting the unit, then proving it answers.

🔴 NOTHING HERE REACHES THE REAL `systemctl` OR THE REAL SERVICE. The command
runner is injected (a recorder), the systemd runtime directory is a path
under a `tempfile.TemporaryDirectory()`, and the health target is a stdlib
`http.server` bound to an ephemeral port on 127.0.0.1 — or a port that was
bound then released, so that nothing listens there.

Run: python3 tests/test_desk_service_start.py
"""
import http.server
import pathlib
import socket
import subprocess
import sys
import tempfile
import threading
import time

RACINE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "hooks"))
from service_start import (  # noqa: E402
    RELAY_UNIT, bring_up, bring_up_relay, health_url, systemd_booted)

failures = []
UNIT = "desk-plateforme.service"


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


class Recorder:
    """A command runner that records and answers, never executes."""

    def __init__(self, failing=None):
        self.commands = []
        self.failing = failing

    def __call__(self, command, **_kwargs):
        self.commands.append(list(command))
        code = 1 if command[1:2] == [self.failing] else 0
        return subprocess.CompletedProcess(command, code, "", "simulated failure"
                                           if code else "")


def serve(status: int, after_s: float = 0.0):
    """A /sante endpoint answering `status`, refusing connections until `after_s`."""
    started = time.monotonic()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server naming
            ready = time.monotonic() - started >= after_s
            code = status if ready and self.path == "/sante" else 503
            body = b'{"etat":"ok"}' if code == 200 else b'{"etat":"degrade"}'
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def free_port() -> int:
    """A port that was free a moment ago and on which nothing listens."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def env_for(port: int) -> dict:
    return {"PLATEFORME_HOTE": "127.0.0.1", "PLATEFORME_PORT": str(port)}


with tempfile.TemporaryDirectory() as tmp:
    booted_dir = pathlib.Path(tmp) / "run-systemd-system"
    booted_dir.mkdir()
    absent_dir = pathlib.Path(tmp) / "no-systemd-here"

    # --- sd_booted(3): the runtime directory decides -------------------------
    check("systemd_booted: directory present", systemd_booted(booted_dir), True)
    check("systemd_booted: directory absent", systemd_booted(absent_dir), False)

    # --- health_url follows desk.env ------------------------------------------
    check("health_url: IPv4 host", health_url(env_for(3445)),
          "http://127.0.0.1:3445/sante")
    check("health_url: IPv6 host", health_url({"PLATEFORME_HOTE": "::1",
                                                 "PLATEFORME_PORT": "8080"}),
          "http://[::1]:8080/sante")

    # --- 1. daemon-reload then RESTART, and a service that answers -------------
    server = serve(200)
    runner = Recorder()
    ok, message = bring_up(UNIT, env_for(server.server_port),
                           runtime_dir=booted_dir, runner=runner, timeout_s=5)
    server.shutdown()
    check("answering service: commands", runner.commands,
          [["systemctl", "daemon-reload"], ["systemctl", "restart", UNIT]])
    check("answering service: success", ok, True)
    check("answering service: the message says what was verified",
          "/sante" in message, True)

    # --- 2. a service that comes up late, within the deadline ------------------
    server = serve(200, after_s=1.0)
    ok, _ = bring_up(UNIT, env_for(server.server_port), runtime_dir=booted_dir,
                     runner=Recorder(), timeout_s=6)
    server.shutdown()
    check("late but within the deadline: success", ok, True)

    # --- 3. nothing ever listens: fatal ----------------------------------------
    started = time.monotonic()
    ok, message = bring_up(UNIT, env_for(free_port()), runtime_dir=booted_dir,
                           runner=Recorder(), timeout_s=1.5)
    elapsed = time.monotonic() - started
    check("never answers: failure", ok, False)
    check("never answers: the deadline is honoured", elapsed < 5, True)
    check("never answers: the message names the health route", "/sante" in message,
          True)

    # --- 4. the route answers 503 (database down): fatal -----------------------
    server = serve(503)
    ok, message = bring_up(UNIT, env_for(server.server_port),
                           runtime_dir=booted_dir, runner=Recorder(), timeout_s=1.5)
    server.shutdown()
    check("503 only: failure", ok, False)
    check("503 only: the last answer is reported", "503" in message, True)

    # --- 5. a failed restart is fatal, and nothing is awaited -------------------
    runner = Recorder(failing="restart")
    started = time.monotonic()
    ok, message = bring_up(UNIT, env_for(free_port()), runtime_dir=booted_dir,
                           runner=runner, timeout_s=30)
    check("failed restart: failure", ok, False)
    check("failed restart: no wait for health", time.monotonic() - started < 5, True)
    check("failed restart: the message names the command",
          "systemctl restart" in message, True)

    # --- 6. a failed daemon-reload stops before the restart --------------------
    runner = Recorder(failing="daemon-reload")
    ok, _ = bring_up(UNIT, env_for(free_port()), runtime_dir=booted_dir,
                     runner=runner, timeout_s=30)
    check("failed daemon-reload: failure", ok, False)
    check("failed daemon-reload: no restart attempted", runner.commands,
          [["systemctl", "daemon-reload"]])

    # --- 7. systemd is not the running init: non-fatal, nothing run -------------
    runner = Recorder()
    ok, message = bring_up(UNIT, env_for(free_port()), runtime_dir=absent_dir,
                           runner=runner, timeout_s=30)
    check("constrained environment: non-fatal", ok, True)
    check("constrained environment: systemctl never called", runner.commands, [])
    check("constrained environment: the message says it was not started",
          "not started" in message, True)

    # --- 8. desk.env without the listening address: fatal, said ---------------
    ok, message = bring_up(UNIT, {}, runtime_dir=booted_dir, runner=Recorder(),
                           timeout_s=1)
    check("no PLATEFORME_HOTE/PORT: failure", ok, False)

    # --- 9. The native TURN relay is restarted on the configuration laid -------
    check("relay unit: the Debian coturn package's", RELAY_UNIT, "coturn.service")
    runner = Recorder()
    ok, message = bring_up_relay(runtime_dir=booted_dir, runner=runner)
    check("relay: success", ok, True)
    check("relay: daemon-reload then restart coturn", runner.commands,
          [["systemctl", "daemon-reload"], ["systemctl", "restart", RELAY_UNIT]])

    # --- 10. A relay that cannot be restarted is fatal, and named ---------------
    ok, message = bring_up_relay(runtime_dir=booted_dir,
                                 runner=Recorder(failing="restart"))
    check("relay restart failure: fatal", ok, False)
    check("relay restart failure: names the unit and its journal",
          "coturn.service could not be restarted" in message
          and "journalctl -u coturn.service" in message, True)

    # --- 11. Not the running init: non-fatal, nothing run ----------------------
    runner = Recorder()
    ok, _ = bring_up_relay(runtime_dir=absent_dir, runner=runner)
    check("relay, constrained environment: non-fatal", ok, True)
    check("relay, constrained environment: systemctl never called",
          runner.commands, [])

# --- 12. activate restarts the relay LAST, and only on the real root ---------
# Last: a relay that cannot start must not stop the agent publication, the
# account or the enrolment LAN sessions need; it still fails the activation.
import contextlib  # noqa: E402
import io  # noqa: E402
import activate  # noqa: E402

calls = []
real_relay = activate.bring_up_relay
try:
    for relay_ok, root, want_status, want_calls in (
            (True, pathlib.Path("/"), 0, 1), (False, pathlib.Path("/"), 1, 1),
            (False, pathlib.Path("/tmp/a-test-root"), 0, 0)):
        calls.clear()
        activate.bring_up_relay = lambda ok=relay_ok: (calls.append(1), (ok, "relay"))[1]
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            status = activate.finish(root, "summary")
        check(f"finish(relay ok={relay_ok}, root={root}): exit status", status, want_status)
        check(f"finish(relay ok={relay_ok}, root={root}): relay restarts", len(calls), want_calls)
finally:
    activate.bring_up_relay = real_relay

if failures:
    print(f"FAILED ({len(failures)})")
    for f in failures:
        print(" -", f)
    sys.exit(1)
print("OK - service restart and health check")
