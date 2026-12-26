"""The side quizzes from the actor to the published weights: off means unchanged, on changes no move, and each one is learned.
Real self-play of the tiny model on one worker (tests/phase5/tape5.py), and the learner's own functions on its records."""
from __future__ import annotations

import copy
import json
import pickle

import numpy as np
import pytest
import torch

from tests.phase5 import tape5
from vespasian.league import model_api, versions
from vespasian.model5 import frames, net, quiz
from vespasian.selfplay import learner
from vespasian.train import ppo
from vespasian.train.ppo import PPOConfig, PPOTrainer
from vespasian.train.ppo5 import FastPPOTrainer

SEED = 53011
ALL = list(quiz.QUIZZES)
ARCH = {"width": 32, "layers": 1}


@pytest.fixture(scope="module")
def tape():
    return tape5.record(SEED, games=6)


def played(tape, quizzes=None, **kw):
    """The tape once more with a program that has these quizzes (None: made as it was before there were any)."""
    from vespasian.selfplay.actor import TrainProgram

    was = TrainProgram.__init__
    if quizzes is not None:
        def init(self, *a, **k):
            was(self, *a, quizzes=quizzes, **k)
        TrainProgram.__init__ = init
    try:
        return tape5.replay(tape, **kw)
    finally:
        TrainProgram.__init__ = was


@pytest.fixture(scope="module")
def plain(tape):
    return played(tape)


@pytest.fixture(scope="module")
def asked(tape):
    return {q: played(tape, [q]) for q in ALL} | {"all": played(tape, ALL)}


def rollout(replay):
    return learner.make_rollout5([p for p, _ in replay.ring])[0]


def model(quizzes=(), seed=SEED):
    return net.make_model5(seed, ARCH, any_size=True, quizzes=quizzes)


CFG = PPOConfig(lr=1e-3, entropy_coef=0.01, batch_size=512, gae_lambda=0.95)


# ---------------------------------------------------------------------------------------------- off is unchanged
def test_without_quizzes_the_records_are_what_they_were(tape, plain, asked):
    assert played(tape, []).ring == plain.ring
    for q, r in asked.items():
        assert r.answers == plain.answers and r.records == plain.records and r.program.c["games"] == plain.program.c["games"]
        for (a, n), (b, k) in zip(r.ring, plain.ring, strict=True):
            head, steps, nums = pickle.loads(a)
            assert n == k and nums.pop("quiz").shape == (n, quiz.width(ALL if q == "all" else [q]))
            assert pickle.dumps((head, steps, nums), protocol=5) == pickle.dumps(pickle.loads(b), protocol=5)
    assert all("quiz" not in pickle.loads(b)[2] for b, _ in plain.ring)
    assert rollout(plain).quiz is None


def test_both_ways_of_making_a_record_carry_the_same_bytes(tape, asked):
    assert played(tape, ALL, from_blocks=False, fast_end=False).ring == asked["all"].ring


def test_all_three_are_the_three_side_by_side(asked):
    whole = rollout(asked["all"]).quiz
    assert torch.equal(whole, torch.cat([rollout(asked[q]).quiz for q in ALL], dim=1))
    assert whole.dtype == torch.int8 and int((whole >= 0).sum()) > 1000
    from vespasian.model5.pack import unpack5
    x = unpack5(asked["all"].ring[0][0])
    assert len(x[0]) == 11 and x[0][9] is None and np.array_equal(x[0][10], pickle.loads(asked["all"].ring[0][0])[2]["quiz"][0])
    both = learner.rollout5_from_samples(x)[0]
    assert torch.equal(both.quiz, torch.from_numpy(np.stack([s[10] for s in x])))


def test_every_label_is_answered_by_real_games(asked):
    lab = rollout(asked["all"]).quiz.numpy()
    for p in quiz.parts(ALL):
        got = lab[:, p.start:p.stop]
        assert len(np.unique(got[got >= 0])) >= min(3, p.classes) and got.max() < p.classes, p.name


@pytest.mark.parametrize("Trainer", [PPOTrainer, FastPPOTrainer])
def test_an_update_without_quizzes_is_the_old_one(plain, asked, Trainer, monkeypatch):
    """The heads are made last, so every other weight starts the same; with the quizzes' weight at 0 their model then learns to
    the last bit what one without them learns (so nothing else of the update is touched)."""
    a, b = model(), model(ALL)
    assert all(torch.equal(v, b.state_dict()[k]) for k, v in a.state_dict().items())
    sa = Trainer(a, CFG, seed=SEED).update(rollout(plain), measure_share=True)
    assert "quiz" not in sa
    monkeypatch.setattr(ppo, "QUIZ_WEIGHT", 0.0)
    sb = Trainer(b, CFG, seed=SEED).update(rollout(asked["all"]), measure_share=True)
    sb.pop("quiz")
    assert sa == sb
    assert all(torch.equal(v, b.state_dict()[k]) for k, v in a.state_dict().items())


# ---------------------------------------------------------------------------------------------- on changes no move
def test_the_heads_never_touch_what_plays(plain, tmp_path):
    batch = rollout(plain).batch
    a, b = model().eval(), model(ALL).eval()
    with torch.no_grad():
        x, y = a(batch, predict=False), b(batch, predict=False)
        assert torch.equal(x.logits, y.logits) and torch.equal(x.value, y.value) and y.quiz is None and y.pred_logits is None
        full = b(batch)
        assert torch.equal(a(batch).logits, full.logits) and set(full.quiz) == {p.name for p in quiz.parts(ALL)}
        assert a(batch).quiz is None
    names = {n for n, _ in b.named_parameters()} - {n for n, _ in a.named_parameters()}
    assert names and all("quiz" in n for n in names)
    assert not {id(p) for n, p in b.named_parameters() if n in names} & {id(p) for p in b.shared_parameters()}
    for bare in (b.drop_quiz_heads(), b.drop_prediction_head()):
        assert not [n for n in bare.state_dict() if "quiz" in n]
        with torch.no_grad():
            assert torch.equal(bare(batch).logits, x.logits) and bare(batch).quiz is None
    assert learner.published(b).keys() == a.state_dict().keys() and learner.published(a).keys() == a.state_dict().keys()


def test_weights_with_and_without_the_heads_load_into_either(plain, tmp_path):
    batch = rollout(plain).batch
    a, b = model(seed=1).eval(), model(ALL, seed=2).eval()
    heads = {k: v.clone() for k, v in b.state_dict().items() if "quiz" in k}
    trained = model(["turn", "game", "hidden"], seed=3).eval()
    a.load_state_dict(trained.state_dict())
    b.load_state_dict(learner.published(trained))
    with torch.no_grad():
        want = trained(batch, predict=False)
        for m in (a, b):
            assert torch.equal(m(batch, predict=False).logits, want.logits)
    assert all(torch.equal(b.state_dict()[k], v) for k, v in heads.items())       # its own, kept
    b.load_state_dict(trained.state_dict())
    assert all(torch.equal(b.state_dict()[k], v) for k, v in trained.state_dict().items())
    with pytest.raises(RuntimeError):                                              # another quiz's heads are not these
        b.load_state_dict(model(["turn"]).state_dict())
    # a version file made as the league and the trial make it
    m = model_api.build(model_api.tiny_config(), seed=0)
    m.load_state_dict(trained.state_dict())
    versions.save_version(tmp_path / "V1.pt", m, version=1, training_step=1)
    raw = torch.load(tmp_path / "V1.pt", weights_only=True)
    assert not [k for k in raw["weights"] if "quiz" in k]


# ---------------------------------------------------------------------------------------------- each one is learned
@pytest.mark.parametrize("Trainer", [PPOTrainer, FastPPOTrainer])
@pytest.mark.parametrize("name", ALL)
def test_each_quiz_is_learned_on_a_fixed_batch(asked, Trainer, name):
    m = model([name])
    ro = learner.rollout5_from_raw([x for p, _ in asked[name].ring for x in learner.raw_samples5(p)][:96])[0]
    tr = Trainer(m, PPOConfig(lr=3e-3, entropy_coef=0.0, batch_size=512, gae_lambda=0.95), seed=SEED)
    first = tr.update(copy.deepcopy(ro))
    for _ in range(60):
        last = tr.update(copy.deepcopy(ro))
    f, l = first["quiz"], last["quiz"]
    names = [f"quiz_{name}_{p}" for p, *_ in quiz.QUIZZES[name]]
    assert set(f) == {f"quiz_{name}_loss", *(f"{n}_{k}" for n in names for k in ("loss", "acc", "base", "labels"))}
    assert all(np.isfinite(v) for v in [*f.values(), *l.values()]) and not last["skipped"]
    assert l[f"quiz_{name}_loss"] < f[f"quiz_{name}_loss"] == pytest.approx(np.mean([f[f"{n}_loss"] for n in names]))
    for n in names:
        assert l[f"{n}_acc"] > f[f"{n}_acc"] and l[f"{n}_acc"] > l[f"{n}_base"] == f[f"{n}_base"], (n, f, l)
    json.dumps(last)


def test_the_two_trainers_agree(asked):
    ro = rollout(asked["all"])
    out = [T(model(ALL), CFG, seed=SEED).update(copy.deepcopy(ro)) for T in (PPOTrainer, FastPPOTrainer)]
    for k, v in out[0]["quiz"].items():
        assert out[1]["quiz"][k] == pytest.approx(v, rel=1e-4, abs=1e-5), k


def test_half_precision_keeps_the_quizzes_in_full(asked):
    ro = rollout(asked["all"])
    m = model(ALL)
    with torch.autocast("cpu", dtype=torch.float16):
        assert all(x.dtype == torch.float32 for x in m(ro.batch).quiz.values())
    st = FastPPOTrainer(m, CFG, amp=True, seed=SEED).update(ro)
    assert not st["skipped"] and all(np.isfinite(v) for v in st["quiz"].values())


def test_the_numbers_are_the_labels_own(asked):
    """_base and _labels against a plain count; the loss and the accuracy of one minibatch against a plain computation."""
    ro = rollout(asked["all"])
    st = FastPPOTrainer(model(ALL), CFG, seed=SEED).update(copy.deepcopy(ro))["quiz"]
    m = model(ALL)
    with torch.no_grad():
        ans = m(ro.batch).quiz
        total, stats = ppo.quiz_parts_loss(ans, ro.quiz.long(), m._quiz_parts)
    by_quiz: dict = {}
    for p, row in zip(quiz.parts(ALL), stats.tolist()):
        lab, x = ro.quiz[:, p.start:p.stop].long(), ans[p.name]
        on = lab >= 0
        assert st[f"quiz_{p.name}_labels"] == int(on.sum()) == row[2]
        assert st[f"quiz_{p.name}_base"] == pytest.approx(max((lab[on] == c).float().mean().item() for c in range(p.classes)))
        want = torch.nn.functional.cross_entropy(x[on], lab[on]).item()
        assert row[0] == pytest.approx(want, rel=1e-5) and row[1] == int((x[on].argmax(-1) == lab[on]).sum())
        by_quiz.setdefault(p.quiz, []).append(want)
    assert float(total) == pytest.approx(sum(np.mean(v) for v in by_quiz.values()), rel=1e-5)
    assert ppo.QUIZ_WEIGHT == 0.1


def test_a_part_without_labels_costs_nothing(asked):
    ro = rollout(asked["game"])
    ro.quiz = torch.full_like(ro.quiz, -1)
    st = FastPPOTrainer(model(["game"]), CFG, seed=SEED).update(ro)
    assert not st["skipped"] and st["quiz"]["quiz_game_loss"] == 0 and st["quiz"]["quiz_game_end_acc"] is None


def test_a_model_and_records_that_do_not_fit_are_refused(plain, asked):
    for quizzes, ro in ((["turn"], rollout(plain)), (["turn"], rollout(asked["game"])), ((), rollout(asked["turn"]))):
        with pytest.raises(ValueError, match="labels a row"):
            FastPPOTrainer(model(quizzes), CFG, seed=SEED).update(ro)
    with pytest.raises(ValueError, match="one batch"):
        learner.make_rollout5([plain.ring[0][0], asked["turn"].ring[0][0]])


# ---------------------------------------------------------------------------------------------- the settings, the league's trainer
def test_the_model_settings_name_them(tmp_path):
    from vespasian import models
    from vespasian.ops import run
    from tests.lookahead.test_settings import V1, V2, raw, render

    plain = models.check(raw(V2))
    assert "quizzes" not in run.trainer_options(render(plain)) and "quizzes" not in render(plain)["settings"]
    s = models.check({**raw(V2), "quizzes": ["game"]})
    cfg = render(s)
    models.check_run_block(cfg)
    assert run.trainer_options(cfg)["quizzes"] == ["game"] and "quizzes" not in run.trainer_options(
        render(models.check({**raw(V2), "quizzes": []})))
    assert models.settings_sha256(s) != models.settings_sha256(plain)
    for bad in (["games"], "game", None, [["game"]]):
        with pytest.raises(models.SettingsError, match="^quizzes: "):
            models.check({**raw(V2), "quizzes": bad})
    with pytest.raises(models.SettingsError, match="^quizzes: .*layout"):
        models.check({**raw(V1), "quizzes": ["game"]})


def test_the_leagues_trainer_trains_saves_and_goes_on_with_them(tmp_path):
    from vespasian.league.trainer5 import Trainer5

    kw = dict(model_config=model_api.tiny_config(), ppo=PPOConfig(batch_size=48), pool="top25", device="cpu", lockstep=True)
    tr = Trainer5(tmp_path, SEED, quizzes=["game", "turn"], **kw)
    try:
        start = tr.snapshot()
        m = model_api.build(model_api.tiny_config(), seed=0)
        m.load_state_dict(start["weights"])
        assert model_api.weights_sha256(m) == model_api.weights_sha256(model_api.build(model_api.tiny_config(), seed=tr.init_seed))
        versions.save_version(tmp_path / "V0.pt", m, version=0, training_step=0)
        tr.add_opponent(0, tmp_path / "V0.pt")
        tr.resume()
        tr.train_updates(2)
        tr.pause()
        st, snap = tr.state(), tr.snapshot()
        assert st["quizzes"] == ["turn", "game"] and st["losses"]["quiz_game_end_base"] > 0 and "quiz_turn_hp_acc" in st["losses"]
        assert not [k for k in tr.model.state_dict() if "quiz" in k]                                  # the playing copy
        assert not [k for k in learner.load_weights(tr.wpath) if "quiz" in k]                         # the published file
        heads = [k for k in snap["weights"] if "quiz" in k]
        assert heads and not all(torch.equal(snap["weights"][k], start["weights"][k]) for k in heads)
        tr.load(snap["weights"], snap["optimizer"], snap["shuffle"])                                  # a resume
        again = tr.snapshot()
        assert all(torch.equal(again["weights"][k], v) for k, v in snap["weights"].items())
        tr.load(net.play_state(start["weights"]), start["optimizer"])                                 # a rollback to a version
        back = tr.snapshot()["weights"]
        assert all(torch.equal(back[k], snap["weights"][k] if k in heads else start["weights"][k]) for k in back)
    finally:
        tr.close()
