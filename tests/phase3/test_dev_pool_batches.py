"""3.2d in a development call: one dev slice often leaves a rare pool entry unfielded, so DEV may add pool batches
like formal does (hunt 2026-12-20)."""
from vespasian.verify import phase3


def test_dev_adds_pool_batches_like_formal():
    assert phase3.DEV["games_max_pool_batches"] == 3
