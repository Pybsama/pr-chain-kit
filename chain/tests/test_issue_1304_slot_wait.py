"""Waiting for the host's check slot does not use up the fold's time limit (#1304)."""
import fcntl
import importlib
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
slots = importlib.import_module("test_issue_496_host_check_slots")

PATIENCE = 120
PASS = ["python", "-c", "pass"]


class SlotWait(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.slots = self.tmp / "slots"
        self.slots.mkdir()

    def fold(self, name, command=PASS, limit=None, **options):
        argv, env = slots._fold_repo(self.tmp, name, command, PATIENCE, self.slots, **options)
        if limit:
            env["PR_CHAIN_FOLD_LIMIT"] = str(limit)
        process = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                   start_new_session=True)
        self.addCleanup(self.end, process)
        return process

    @staticmethod
    def end(process):
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
        process.communicate()

    def enough(self):
        """A limit that this computer keeps easily, however busy it is now."""
        began = time.monotonic()
        out, err = self.fold("measure").communicate(timeout=PATIENCE)
        self.assertIn('"new"', out, err)
        return round(3 * (time.monotonic() - began) + 2, 1)

    def test_a_slot_that_is_taken_longer_than_the_limit_does_not_stop_the_fold(self):
        limit = self.enough()
        with open(self.slots / "slot-1.lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            waiting = self.fold("waits", limit=limit)
            time.sleep(limit + 1)
            self.assertIsNone(waiting.poll(), "the fold ended while it was waiting")
        out, err = waiting.communicate(timeout=PATIENCE)
        self.assertEqual(waiting.returncode, 0, out + err)

    def test_the_limit_still_stops_a_check_that_hangs_and_leaves_nothing_running(self):
        started = self.tmp / "started"
        hang = f"import os, pathlib, time; pathlib.Path({str(started)!r}).write_text(str(os.getpid())); time.sleep(600)"
        limit = self.enough()
        hangs = self.fold("hangs", ["python", "-c", hang], limit=limit)
        _out, err = hangs.communicate(timeout=PATIENCE)
        self.assertIn(f"fold.py: timed out after {limit:g} s", err)
        self.assertEqual(hangs.returncode, -signal.SIGKILL)
        with self.assertRaises(ProcessLookupError):
            for _ in range(50):  # a killed process stays visible until its new parent has collected it
                os.kill(int(started.read_text()), 0)
                time.sleep(0.1)

    def test_another_pull_request_gets_its_turn_between_two_test_files(self):
        done = self.tmp / "done"
        script = f"import time; time.sleep(0.3); open({str(done)!r}, 'a').write('x')\n"
        files = {f"test_slot_{number}.py": script for number in range(8)}
        turn = []

        def other():
            with open(self.slots / "slot-1.lock", "a") as lock:
                while not turn:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        turn.append(len(done.read_text()))
                    except BlockingIOError:
                        time.sleep(0.1)

        many = self.fold("many", check_name="python-suite", test_script=files)
        began = time.monotonic()
        while not done.exists() and time.monotonic() - began < PATIENCE:
            time.sleep(0.01)
        waiter = threading.Thread(target=other)
        waiter.start()
        out, err = many.communicate(timeout=PATIENCE)
        waiter.join()
        self.assertEqual((many.returncode, done.read_text()), (0, "x" * 8), out + err)
        self.assertLess(turn[0], 8, "the other one had to wait for all files")


if __name__ == "__main__":
    unittest.main()
