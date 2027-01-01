"""Exercise the protected reset with real curl against a local Moonraker stub."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest


ROOT = Path(__file__).resolve().parents[1]
INFO = "/printer/info"
MOTOR = "/printer/objects/query?motor_control=motor_ready"
JOB = "/printer/objects/query?print_stats=state"
RESET = "/printer/firmware_restart"
READY = (INFO, 200, {"result": {"state": "ready"}})
FAULT = (INFO, 200, {"result": {"state": "error"}})
DISCONNECTED = {"error": {"code": 503, "message": "Klippy Host not connected"}}
REJECTED = (RESET, 503, DISCONNECTED)
ACCEPTED = (RESET, 200, {"result": "ok"})


def motor(ready):
    return MOTOR, 200, {"result": {"status": {"motor_control": {"motor_ready": ready}}}}


def job(state):
    return JOB, 200, {"result": {"status": {"print_stats": {"state": state}}}}


class MoonrakerStub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self):
        self.server.calls.append((self.command, self.path))
        if self.server.responses:
            _, status, body = self.server.responses.pop(0)
        else:
            status, body = 500, {}
        if status is None:
            # Connection dropped without a response after receiving the POST.
            return
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    do_GET = do_POST = respond


class ProtectedRestartTests(unittest.TestCase):
    def run_sequence(self, sequence, *, success=False, host_reload=True, motor_timeout=4,
                     switch_recovery=False):
        with tempfile.TemporaryDirectory() as temp, HTTPServer(("127.0.0.1", 0), MoonrakerStub) as server:
            sleep = Path(temp, "sleep")
            sleep.write_bytes(b"#!/bin/sh\nexit 0\n")
            sleep.chmod(0o755)
            env = dict(os.environ, PATH=temp + os.pathsep + os.environ["PATH"],
                       MOONRAKER_URL="http://127.0.0.1:%d" % server.server_port,
                       K2_CURL="curl", NO_PROXY="127.0.0.1", no_proxy="127.0.0.1",
                       K2_WAIT_FOR_KLIPPY_STARTUP=str(int(host_reload)),
                       K2_FIRMWARE_RESTART_ATTEMPTS="1", K2_MOTOR_READY_TIMEOUT=str(motor_timeout),
                       K2_DEFER_FIRMWARE_RESTART="0")
            server.calls = []
            server.responses = list(sequence)
            thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
            thread.start()
            try:
                command = ["sh", "scripts/firmware_restart.sh"]
                if switch_recovery:
                    command.append("--switch-recovery")
                    env["K2_FIRMWARE_RESTART_ATTEMPTS"] = "3"
                run = subprocess.run(command, cwd=ROOT,
                                     env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, timeout=30)
            finally:
                server.shutdown()
                thread.join()
        expected = [("POST" if path == RESET else "GET", path) for path, _, _ in sequence]
        self.assertEqual(server.calls, expected, run.stdout)
        self.assertEqual(run.returncode, 0 if success else 1, run.stdout)
        return run.stdout

    def test_switch_recovery_requires_standby_and_never_replays_post(self):
        for status in (job("paused"), job("printing"), job("complete"), (JOB, 503, DISCONNECTED)):
            self.run_sequence([status], switch_recovery=True)
        for failure in (REJECTED, (RESET, None, None)):
            self.run_sequence([job("standby"), failure], switch_recovery=True)
        self.run_sequence([job("standby"), ACCEPTED, READY, motor(False), motor(True), READY],
                          success=True, switch_recovery=True)

    def test_long_waits_show_progress_without_extra_requests_or_resets(self):
        starting = (INFO, 200, {"result": {"state": "startup"}})
        output = self.run_sequence(
            [starting] * 5 + [READY, motor(True), job("standby"), ACCEPTED] +
            [starting] * 5 + [READY] + [motor(False)] * 5 + [motor(True), READY],
            success=True, motor_timeout=6)
        self.assertIn("Waiting for Klippy and the K2 motor controller (check 5 of 6)", output)
        self.assertIn("Waiting for Klipper after firmware reset (check 5 of 60)", output)
        self.assertIn("Waiting for K2 motor initialization (check 5 of 6)", output)

    def test_transient_fault_clears_before_first_reset(self):
        # The initial fault arrives on the very last startup poll.
        starting = (INFO, 200, {"result": {"state": "startup"}})
        self.run_sequence([
            starting, starting, starting, FAULT, (INFO, 503, DISCONNECTED),
            starting, READY, motor(True), job("standby"),
            ACCEPTED, READY, motor(True), READY,
        ], success=True)

    def test_rejected_reset_waits_for_reconnect_motors_and_idle(self):
        self.run_sequence([
            FAULT, FAULT, (JOB, 503, DISCONNECTED), REJECTED,
            (INFO, 503, DISCONNECTED), (INFO, 200, {"result": {"state": "startup"}}),
            READY, motor(False), READY, motor(True), job("standby"), ACCEPTED,
            READY, motor(False), motor(True), READY,
        ], success=True)

    def test_reconnect_timeout_and_second_rejection_stop(self):
        start = [FAULT, FAULT, job("standby"), REJECTED]
        self.run_sequence(start + [(INFO, 503, DISCONNECTED)] * 4)
        self.run_sequence(start + [READY, motor(False)] * 4)
        self.run_sequence(start + [READY, motor(True), job("standby"), REJECTED])

    def test_recheck_activity_before_retry(self):
        for activity in (job("printing"), job("paused"), (JOB, 503, DISCONNECTED)):
            with self.subTest(activity=activity):
                self.run_sequence([FAULT, FAULT, job("standby"), REJECTED,
                                   READY, motor(True), activity])

    def test_ambiguous_or_failed_post_is_never_replayed(self):
        for response in [(RESET, 503, {"error": {"code": 503, "message": "Klippy Disconnected"}}),
                         (RESET, 500, DISCONNECTED), (RESET, 200, {}), (RESET, None, None)]:
            with self.subTest(response=response):
                self.run_sequence([FAULT, FAULT, job("standby"), response])
        self.run_sequence([job("standby"), REJECTED], host_reload=False)

    def test_retried_reset_still_requires_final_checks(self):
        start = [FAULT, FAULT, job("standby"), REJECTED, READY, motor(True),
                 job("standby"), ACCEPTED, READY]
        self.run_sequence(start + [motor(False)] * 4)
        self.run_sequence(start + [motor(True), FAULT])


if __name__ == "__main__":
    unittest.main()
