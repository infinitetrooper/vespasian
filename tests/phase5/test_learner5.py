"""The learner process on Rust-frame records (part B): model kind dispatch and the rollout built from pack5 records,
proved equal to what the actor computed (the identity half of the Rust-frame path). Written before the code.

Contract (vespasian/selfplay/learner.py, extended; the Phase 2 path unchanged):
    make_model(width, seed, kind="thin", arch=None)   kind "thin" -> Phase 2's ThinNet (as today); "full5" ->
        vespasian.model5.net.make_model5(seed, arch) (width ignored)
    make_rollout5(payloads) -> (Rollout with a Batch5 holding the opponent arrays, mean entropy)
        payloads: ring records of vespasian.model5.pack.pack5. The batch is collate5 of the decoded arrays (padded
        buckets) with the opponent arrays; opp_label -1 where there is no label.
    learner_main(spec...) with spec["model"] = "full5" reads pack5 records and trains FullNet with the trainer named by
        spec["trainer"] ("reference" = PPOTrainer, "fast" = FastPPOTrainer; default "fast").
"""
from __future__ import annotations

import torch

SEED_L5 = 51402


def test_model_kind_dispatch():
    from vespasian.model.net import ThinNet
    from vespasian.model5.net import FullNet, make_model5
    from vespasian.selfplay.learner import make_model, weights_sha256

    assert isinstance(make_model(32, 1), ThinNet)
    assert isinstance(make_model(32, 1, kind="thin"), ThinNet)
    m = make_model(0, SEED_L5, kind="full5")
    assert isinstance(m, FullNet) and weights_sha256(m) == weights_sha256(make_model5(seed=SEED_L5))


def test_learner_recomputes_exactly_what_the_actor_computed(multi):
    """The log-probabilities the actor stored (from its own forward pass on the decoded block) equal the learner's
    recomputation from the ring record with the same weights (fp32, CPU; 1e-5)."""
    from tests.phase5.test_pack5 import _traj
    from vespasian.model.sampling import full_probs
    from vespasian.model5.batch import collate5
    from vespasian.model5.net import make_model5
    from vespasian.model5.pack import pack5
    from vespasian.rsenc import wire
    from vespasian.selfplay.learner import make_rollout5

    rows, arrays = multi
    blocks, ns, opp, nums = _traj(rows, arrays, k=24)
    model = make_model5(seed=SEED_L5).eval()
    acted = []
    for b, n in zip(blocks, ns):
        a = wire.decode(b)
        a.n = n
        acted.append(a)
    with torch.no_grad():
        lp = full_probs(model(collate5(acted), predict=False).logits).log()
    nums = dict(nums, logp=[float(lp[i, nums["action"][i]]) for i in range(len(blocks))])
    ro, ent = make_rollout5([pack5(blocks, ns, opp, **nums)])
    with torch.no_grad():
        out = model(ro.batch)
    lp2 = torch.log_softmax(out.logits.float(), -1).gather(1, ro.actions[:, None]).squeeze(1)
    assert torch.allclose(lp2, ro.old_logp, atol=1e-5, rtol=0)
    assert out.pred_logits is not None
    lab = ro.opp_label
    assert bool((lab[lab >= 0] < ro.batch["o_n"][lab >= 0]).all())
    assert bool((lab == -1).any()) and bool((lab >= 0).any())
