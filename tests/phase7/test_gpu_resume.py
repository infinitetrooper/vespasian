"""Resume and rollback with an adapted learning rate and the minibatch-shuffle generator through the production path, on the Mac's GPU with the full-size
model and the real run's settings (vespasian/bench/gpu_resume.py has the method). About 8 minutes of GPU, so it is not in
the fast suite: it runs only when asked for, on a machine where nothing else uses the GPU:

    VESPASIAN_GPU_TESTS=1 python -m pytest tests/phase7/test_gpu_resume.py -s
"""
from __future__ import annotations

import json
import os

import pytest
import torch

gpu = pytest.mark.skipif(os.environ.get("VESPASIAN_GPU_TESTS") != "1" or not torch.backends.mps.is_available(),
                         reason="minutes of the Mac's GPU: set VESPASIAN_GPU_TESTS=1")


@gpu
def test_resume_and_rollback_on_the_gpu_restore_everything_saved(tmp_path):
    from vespasian.bench import gpu_resume

    r = gpu_resume.run(tmp_path / "out")
    s = r["arms"]["resume-1"]["settings"]
    assert s["device"] == "mps" and not s["amp"] and s["params"] > 4_500_000 and s["ppo"]["batch_size"] == 8192
    assert all(r["exact"].values()), r["exact"]
    assert "learning rate" in r["controls"]["guard_refused"]
    assert set(r["controls"]["witness_saw"]) == {"lr", "optimizer"}
    assert "shuffle generator" in r["controls"]["no_shuffle_refused"]
    assert r["ok"]
    print(json.dumps(r["distances"], indent=1))              # the GPU's drift: information, no mark
