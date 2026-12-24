"""Tests for CPUSetSetter-style per-core CPU load sampler and parked indicator."""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)
import _env_guard  # noqa: E402, F401 - must precede chudong_toolbox imports

from chudong_toolbox.modules.sched import core_load  # noqa: E402


class TestCoreLoad(unittest.TestCase):
    def test_compute_utilization_normal(self) -> None:
        prev = [
            core_load.CoreSample(idle=100, kernel=200, user=100),
            core_load.CoreSample(idle=100, kernel=100, user=0),
        ]
        curr = [
            core_load.CoreSample(idle=150, kernel=300, user=200),  # total=200, idle=50 => 75%
            core_load.CoreSample(idle=200, kernel=200, user=0),    # total=100, idle=100 => 0%
        ]
        self.assertEqual(core_load.compute_utilization(prev, curr), [75.0, 0.0])

    def test_compute_utilization_zero_delta_safe(self) -> None:
        s = [core_load.CoreSample(idle=10, kernel=20, user=30)]
        self.assertEqual(core_load.compute_utilization(s, s), [0.0])

    def test_is_likely_parked(self) -> None:
        self.assertTrue(core_load.is_likely_parked(0.0))
        self.assertTrue(core_load.is_likely_parked(0.2))
        self.assertFalse(core_load.is_likely_parked(5.0))

    def test_sampler_first_poll_baselines(self) -> None:
        sampler = core_load.CoreLoadSampler()
        s1 = [core_load.CoreSample(idle=0, kernel=100, user=0)]
        s2 = [core_load.CoreSample(idle=40, kernel=180, user=20)]  # total=100, idle=40 => 60%
        with mock.patch.object(core_load, "sample_core_times", side_effect=[s1, s2]):
            self.assertIsNone(sampler.poll())
            self.assertEqual(sampler.poll(), [60.0])


if __name__ == "__main__":
    unittest.main()
