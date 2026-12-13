"""Replay the same native timing rules that the macOS app links."""
import ctypes
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
WAIT, SEND, READBACK, REFRESH = range(4)


class CallTiming(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        target = Path(temp.name) / "relay-timing"
        flag = "-dynamiclib" if sys.platform == "darwin" else "-shared"
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", flag, "-fPIC",
                        str(ROOT / "RelayTiming.c"), "-o", str(target)], check=True)
        cls.rules = ctypes.CDLL(str(target))
        cls.rules.relay_next_action.argtypes = [ctypes.c_int] * 5 + [ctypes.c_double] * 3
        cls.rules.relay_next_action.restype = ctypes.c_int

    def decide(self, *, active=True, text=False, final=False, incomplete=False,
               pending=False, stable=0.0, quiet=0.0, elapsed=4.0):
        return self.rules.relay_next_action(active, text, final, incomplete, pending,
                                             stable, quiet, elapsed)

    def first_action(self, *, start=0.0, **case):
        for tick in range(round(start / 0.05), 501):
            age = tick * 0.05
            action = self.decide(stable=age, quiet=age, **case)
            if action != WAIT:
                return action, round(age, 2)
        self.fail("fixture never progressed")

    def test_thinking_pause_does_not_dispatch_even_with_asr_final(self):
        for final in (False, True):
            for t in (0.45, 0.8, 1.55, 2.0, 3.0):
                with self.subTest(final=final, seconds=t):
                    self.assertEqual(self.decide(text=True, final=final, pending=True,
                                                 stable=t, quiet=t), WAIT)
            self.assertEqual(self.first_action(text=True, final=final), (SEND, 3.2))

    def test_open_fragment_never_dispatches_from_timeout(self):
        for quiet in (1.55, 3.2, 9, 45, 180):
            self.assertEqual(self.decide(text=True, final=True, incomplete=True,
                                         pending=True, stable=quiet, quiet=quiet,
                                         elapsed=quiet), WAIT)

    def test_resume_resets_quiet_window_before_single_send(self):
        timeline = [
            dict(text=True, final=True, stable=2.7, quiet=2.7),
            dict(text=True, stable=2.8, quiet=0.02),
            dict(text=True, stable=0.1, quiet=0.1),
            dict(text=True, final=True, stable=3.1, quiet=3.1),
            dict(text=True, final=True, stable=3.2, quiet=3.2),
            dict(active=False, text=True, final=True, stable=5, quiet=5),
        ]
        self.assertEqual([self.decide(**state) for state in timeline],
                         [WAIT, WAIT, WAIT, WAIT, SEND, WAIT])

    def test_recent_audio_or_new_text_prevents_cutoff_even_on_long_turn(self):
        self.assertEqual(self.decide(text=True, stable=8, quiet=0.1, elapsed=46), WAIT)
        self.assertEqual(self.decide(text=True, stable=0.1, quiet=8, elapsed=46), WAIT)
        self.assertEqual(self.decide(text=True, stable=3.2, quiet=3.2, elapsed=46), SEND)

    def test_pending_reply_does_not_compete_with_user(self):
        self.assertEqual(self.decide(pending=True, quiet=0.2), WAIT)
        self.assertEqual(self.decide(text=True, pending=True, stable=0.2, quiet=0.6), WAIT)
        self.assertEqual(self.decide(text=True, pending=True, stable=3.2, quiet=3.2), SEND)
        self.assertEqual(self.first_action(pending=True), (READBACK, 0.55))

    def test_hangup_is_silent_and_idle_can_refresh(self):
        self.assertEqual(self.decide(active=False, pending=True, quiet=4), WAIT)
        self.assertEqual(self.decide(pending=True, quiet=0.6, elapsed=26), READBACK)
        self.assertEqual(self.decide(quiet=3, elapsed=26), REFRESH)

    def test_playback_budgets_unchanged(self):
        self.assertEqual(self.rules.relay_reopen_delay_ms(), 160)
        self.assertEqual(self.rules.relay_readback_budget_ms(), 1200)
