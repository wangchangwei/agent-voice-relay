"""Synthetic acoustic levels and turn timing; not a microphone benchmark."""
import ctypes
import math

import test_call_timing as timing
from test_call_timing import READBACK, SEND, WAIT
import unittest


class CaptureRobustness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Reuse the same compiler and native policy setup as the timing replay.
        timing.CallTiming.setUpClass.__func__(cls)

    def decide(self, *, pending, text, quiet, stable=3.3):
        return self.rules.relay_next_action(True, text, False, False, pending, stable, quiet, 5.0)

    def levels_until_readback(self, detector):
        last_active = 0.0
        for index in range(1, 151):
            elapsed = index / 50.0
            # Steady fan-like envelope, with peaks consistently above the old 0.012 threshold.
            amplitude = 0.021 + 0.0012 * math.sin(index * 0.3)
            if detector(amplitude):
                last_active = elapsed
            if self.decide(pending=True, text=False, quiet=elapsed - last_active) == READBACK:
                return elapsed
        return None

    def test_old_peak_gate_stalls_on_steady_background(self):
        self.assertIsNone(self.levels_until_readback(lambda peak: peak > 0.012))
        self.assertEqual(self.decide(pending=True, text=False, quiet=0.6), READBACK)

    def test_whole_turn_prioritizes_recent_speech(self):
        self.assertEqual(self.decide(pending=True, text=True, quiet=0.1), WAIT)
        self.assertEqual(self.decide(pending=True, text=True, quiet=2.9), WAIT)
        self.assertEqual(self.decide(pending=True, text=True, quiet=3.2), SEND)

    def test_playback_completion_has_no_artificial_capture_gap(self):
        self.rules.relay_capture_delay_ms.argtypes = [ctypes.c_int]
        self.rules.relay_capture_delay_ms.restype = ctypes.c_int
        onset_ms = 80
        old_ms = 160
        self.assertGreater(old_ms, onset_ms)
        self.assertEqual(self.rules.relay_capture_delay_ms(1), 0)
        self.assertEqual(self.rules.relay_capture_delay_ms(0), old_ms)

    def test_pending_result_waits_for_first_frame_after_playback(self):
        self.rules.relay_capture_ready_action.argtypes = [ctypes.c_int] * 6 + [ctypes.c_double] * 3
        self.rules.relay_capture_ready_action.restype = ctypes.c_int
        decide = self.rules.relay_capture_ready_action
        self.assertEqual(decide(1, 0, 0, 0, 0, 1, 3, 3, 3), WAIT)
        self.assertEqual(decide(1, 1, 0, 0, 0, 1, 3, 0.1, 3), WAIT)
        self.assertEqual(decide(1, 1, 0, 0, 0, 1, 3, 0.6, 3), READBACK)
        self.assertEqual(decide(0, 1, 0, 0, 0, 1, 3, 3, 3), WAIT)

    def test_candidate_gate_allows_readback_over_steady_background(self):
        classifier = self.new_gate()
        read_at = self.levels_until_readback(classifier)
        self.assertIsNotNone(read_at)
        self.assertLess(read_at, 1.25)

    def test_voice_onsets_still_count_after_calibration_and_in_quiet(self):
        quiet = self.new_gate()
        self.assertFalse(quiet(0.002))
        self.assertTrue(quiet(0.025), "first syllable must not wait for calibration")
        noisy = self.new_gate()
        self.assertTrue(noisy(0.022))
        for _ in range(50):
            last = noisy(0.022)
        self.assertFalse(last)
        for level in (0.055, 0.040, 0.050, 0.043):
            self.assertTrue(noisy(level), "detect voice above the learned floor")

    def test_calibration_survives_an_input_gap_and_honors_next_onset(self):
        gate = self.new_gate()
        for _ in range(50):
            gate(0.021)
        # No frames while playback owns the speaker. Same call, same gate.
        self.assertFalse(gate(0.021), "stationary floor remains available after playback")
        self.assertTrue(gate(0.045), "a new syllable still counts over the prior floor")
        self.assertEqual(self.decide(pending=True, text=False, quiet=0.02), WAIT)

    def test_noise_spike_delays_readback_but_does_not_permanently_block(self):
        gate = self.new_gate()
        for _ in range(60):
            gate(0.022)
        self.assertTrue(gate(0.15))
        self.assertFalse(gate(0.022))
        self.assertEqual(self.decide(pending=True, text=False, quiet=0.2), WAIT)
        self.assertEqual(self.decide(pending=True, text=False, quiet=0.6), READBACK)

    def test_microphone_quiet_does_not_override_open_draft(self):
        self.assertEqual(self.rules.relay_next_action(True, True, True, True, True,
                                                      10.0, 10.0, 10.0), WAIT)

    def test_issue_four_louder_stationary_floor_does_not_stall_a_call(self):
        for nominal in (0.049, 0.060):
            with self.subTest(nominal=nominal):
                gate = self.new_gate()
                last_active = 0.0
                submissions = 0
                first_readback = None
                for frame in range(1, 301):
                    t = frame / 50
                    level = nominal + 0.0012 * math.sin(frame * 0.3)
                    if gate(level): last_active = t
                    silence = t - last_active
                    if self.decide(pending=True, text=False, quiet=silence) == READBACK and first_readback is None:
                        first_readback = t
                    if submissions == 0 and self.decide(pending=True, text=True, quiet=silence) == SEND:
                        self.assertGreaterEqual(silence, 3.2)
                        submissions += 1
                self.assertIsNotNone(first_readback)
                self.assertEqual(submissions, 1)
                self.assertFalse(gate(nominal))
                self.assertTrue(gate(0.12))

    def test_loud_onset_or_clipping_is_not_immediately_background(self):
        gate = self.new_gate()
        for _ in range(75):
            gate(0.060)
        for level in (0.13, 0.17, 0.12, 0.15, 0.11):
            self.assertTrue(gate(level))
        clipped = self.new_gate()
        self.assertTrue(all(clipped(0.99) for _ in range(120)))

    def test_call_replay_fan_readback_then_thinking_pause_and_one_followup(self):
        decide = self.rules.relay_capture_ready_action
        decide.argtypes = [ctypes.c_int] * 6 + [ctypes.c_double] * 3
        decide.restype = ctypes.c_int
        delay = self.rules.relay_capture_delay_ms
        delay.argtypes = [ctypes.c_int]
        delay.restype = ctypes.c_int
        gate = self.new_gate()

        # Continuous fan. The initial result is eventually playable.
        read_at = self.levels_until_readback(gate)
        self.assertIsNotNone(read_at)
        self.assertAlmostEqual(read_at, 1.02, places=2)

        # Simulated audio backend starts supplying buffers 40 ms after open.
        # That fixture captures an onset at 80 ms; slower hardware might not.
        first_frame = (delay(1) + 40) / 1000
        self.assertLessEqual(first_frame, 0.08)
        self.assertGreater((160 + 40) / 1000, 0.08)
        self.assertEqual(decide(1, 0, 0, 0, 0, 1, 0, 5, 0.02), WAIT)
        self.assertFalse(gate(0.022))
        self.assertTrue(gate(0.045))
        self.assertEqual(decide(1, 1, 0, 0, 0, 1, 0, 0.02, 0.08), WAIT)

        decisions = []
        sent = False
        for tick in range(1, 394):
            now = tick / 50
            # Draft arrives after onset, then gets a new recognition segment
            # roughly three seconds later. Partial text blocks other readback.
            if now < 3.4:
                has_text, incomplete, since_change = True, True, now
                level = 0.05 if now < 0.4 else 0.022
            else:
                has_text, incomplete, since_change = True, False, now - 3.6
                level = 0.055 if now < 3.6 else 0.022
            if tick == 1 or gate(level):
                last_active = now
            action = decide(not sent, True, has_text, True, incomplete, True,
                            since_change, now - last_active, now)
            if action != WAIT: decisions.append((action, now))
            if action == SEND: sent = True
        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0][0], SEND)
        self.assertGreaterEqual(decisions[0][1], 6.8)
        self.assertLessEqual(decisions[0][1], 6.86)

    def new_gate(self):
        class Gate(ctypes.Structure):
            _fields_ = [("floor", ctypes.c_double), ("anchor", ctypes.c_double),
                        ("steady", ctypes.c_double)]
        fn = self.rules.relay_sound_activity
        fn.argtypes = [ctypes.POINTER(Gate), ctypes.c_double, ctypes.c_double]
        fn.restype = ctypes.c_int
        state = Gate()
        return lambda level: bool(fn(ctypes.byref(state), level, 0.02))
