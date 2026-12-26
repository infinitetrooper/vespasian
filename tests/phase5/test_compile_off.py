"""User decision 2026-12-20, "Turn it off (Recommended)": real runs train eager (torch.compile off). On this Mac's GPU
compile gave no speed-up and, after the learner speed-up, crashed on its first update (a fused Metal kernel over the
31-buffer limit)."""
from vespasian.ops import runcfg


def test_real_runs_train_eager():
    assert runcfg.real_trainer()["compile"] is False
