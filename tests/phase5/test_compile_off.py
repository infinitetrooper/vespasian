"""User decision 2026-12-20, "Turn it off (Recommended)": training runs eager (torch.compile off) in the formal
profile, which also feeds real runs (ops/runcfg.real_trainer) and the league trainer (league/trainer5). On this
Mac's GPU compile gave no speed-up and, after the learner speed-up, crashed on its first update (a fused Metal
kernel over the 31-buffer limit)."""
from vespasian.ops import runcfg
from vespasian.selfplay.run5 import PROFILES5


def test_formal_profile_trains_eager():
    assert PROFILES5["formal"]["compile"] is False
    assert PROFILES5["dev"]["compile"] is False


def test_real_runs_train_eager():
    assert runcfg.real_trainer()["compile"] is False
