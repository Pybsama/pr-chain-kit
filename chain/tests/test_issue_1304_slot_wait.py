"""Waiting for the host's check slot does not use up the fold's time limit (#1304)."""
import fcntl
import importlib
import importlib.machinery
import importlib.util
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def wrapper(self, env, limit, wait_limit):
        root = Path(__file__).resolve().parents[2]
        loader = importlib.machinery.SourceFileLoader("prchain_slot_wait_test", str(root / "bin/pr-chain"))
        pc = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        with patch.dict(os.environ, env):
            loader.exec_module(pc)
        pc.fold_timeout = lambda: limit
        pc.CHECK_SLOT_WAIT = wait_limit
        pc.FOLD_LOCKS = self.tmp / "fold-locks"
        pc.FOLD_LOCKS.mkdir()
        pc.fetch = lambda _info: "main"
        pc.branch_head = lambda _info: "head"
        pc.needs_main = lambda _head, _main: True
        pc.fold_worktree = lambda _pr: Path(env["KIT_TRAIN"])
        pc.heal_train = lambda _train: None
        pc.pr_info = lambda _pr: {"headRefOid": "head"}
        pc.ledger = lambda **_kwargs: None
        pc.record_fold_flakes = lambda *_args: None
        return pc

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

    def test_accumulated_slot_wait_stops_at_its_own_limit(self):
        slot_wait_limit, fold_limit = 0.25, 30
        _argv, env = slots._fold_repo(self.tmp, "wait-cap", PASS, fold_limit, self.slots)
        pc = self.wrapper(env, fold_limit, slot_wait_limit)
        state, waiting = {}, threading.Event()

        def observed_spawn(cmd, env=None, cwd=None, timeout=300, input=None):
            process = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.PIPE if input is not None else None,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
            state.update(process=process, timeout=timeout)
            output, errors = [], []

            def read_stdout():
                for line in process.stdout:
                    output.append(line)
                    if "waiting for host check slot" in line:
                        waiting.set()

            out_thread = threading.Thread(target=read_stdout, daemon=True)
            err_thread = threading.Thread(target=lambda: errors.append(process.stderr.read()), daemon=True)
            out_thread.start()
            err_thread.start()
            process.wait(timeout=timeout)
            out_thread.join()
            err_thread.join()
            return subprocess.CompletedProcess(cmd, process.returncode, "".join(output), "".join(errors))

        pc._spawn = observed_spawn
        result = {}

        def run_fold():
            try:
                result["value"] = pc.fold(496, {"number": 496, "headRefOid": "head", "isCrossRepository": False})
            except RuntimeError as exc:
                result["error"] = exc

        with patch.dict(os.environ, env):
            with open(self.slots / "slot-1.lock", "a") as holder:
                fcntl.flock(holder, fcntl.LOCK_EX)
                worker = threading.Thread(target=run_fold)
                worker.start()
                try:
                    self.assertTrue(waiting.wait(20), "fold did not reach the held slot")
                    time.sleep(slot_wait_limit + 0.25)
                    self.assertEqual(state["timeout"], fold_limit + slot_wait_limit)
                    self.assertIsNotNone(state["process"].poll(),
                                         f"wrapper left fold waiting beyond the {slot_wait_limit}s cap")
                finally:
                    fcntl.flock(holder, fcntl.LOCK_UN)
                worker.join(timeout=20)
        self.assertFalse(worker.is_alive(), "fold wrapper did not finish after its slot was released")
        self.assertIn("error", result, result)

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
