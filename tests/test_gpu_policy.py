# SPDX-License-Identifier: GPL-3.0-only
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from gpu_policy import Discovery, MODE_VAR, mode, require_cuda

CUDA = 'time=now level=INFO msg="inference compute" id=0 library=CUDA compute=8.9 total="11.6 GiB"'
CPU = 'time=now level=INFO msg="inference compute" id=cpu library=cpu'
SUMMARY = 'time=now level=INFO msg="vram-based default context" total_vram="11.6 GiB" default_num_ctx=4096'


class GpuPolicyTests(unittest.TestCase):
    def test_explicit_cpu_bypasses_probe(self):
        with patch.dict(os.environ, {MODE_VAR: "cpu"}), patch("gpu_policy.subprocess.run") as run:
            require_cuda()
            run.assert_not_called()

    def test_nvidia_success(self):
        with patch.dict(os.environ, {MODE_VAR: "nvidia"}), patch("gpu_policy.subprocess.run") as run:
            run.return_value.returncode = 0
            require_cuda()
            self.assertEqual(run.call_args.kwargs["timeout"], 5)

    def test_nvidia_unavailable_fails_closed(self):
        with patch.dict(os.environ, {MODE_VAR: "nvidia"}), patch("gpu_policy.subprocess.run") as run:
            run.return_value.returncode = 1
            with self.assertRaisesRegex(RuntimeError, "CPU fallback blocked"):
                require_cuda()
            run.side_effect = subprocess.TimeoutExpired("probe", 5)
            with self.assertRaises(RuntimeError):
                require_cuda()

    def test_invalid_mode(self):
        with patch.dict(os.environ, {MODE_VAR: "auto"}):
            with self.assertRaises(RuntimeError):
                mode()

    def test_cuda_discovery_requires_summary(self):
        d = Discovery()
        d.observe(CUDA)
        self.assertFalse(d.finished.is_set())
        d.observe(SUMMARY)
        self.assertTrue(d.finished.is_set())
        self.assertTrue(d.accepted)

    def test_cpu_only_discovery_rejected(self):
        d = Discovery()
        d.observe(CPU)
        d.observe(SUMMARY.replace("11.6 GiB", "0 B"))
        self.assertTrue(d.finished.is_set())
        self.assertFalse(d.accepted)
        d.observe(CUDA)
        self.assertFalse(d.accepted)

    def test_unrecognized_or_zero_vram_rejected(self):
        for line in (SUMMARY.replace("11.6 GiB", "0 B"),
                     SUMMARY.replace("11.6 GiB", "unknown"),
                     SUMMARY.replace('total_vram="11.6 GiB"', "")):
            d = Discovery()
            d.observe(CUDA)
            d.observe(line)
            self.assertTrue(d.finished.is_set())
            self.assertFalse(d.accepted)

    def test_no_cuda_log_rejected_even_with_positive_vram(self):
        d = Discovery()
        d.observe(SUMMARY)
        self.assertFalse(d.accepted)


if __name__ == "__main__":
    unittest.main()
