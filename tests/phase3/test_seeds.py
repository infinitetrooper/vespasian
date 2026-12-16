"""Check 3.0b (written before the code): formal runs use fresh seeds never used in development.

vespasian/calc/seeds.py:
    fresh_run_seed() -> int                     from the operating system, 0 <= seed < 2**63
    derive(run_seed, name) -> int               deterministic (sha256 of run seed and name), 0 <= x < 2**32,
                                                different names give different seeds
    SeedRegister(path)                          the development-seed register (runs/phase-3/seeds-dev.jsonl)
        .add(run_seed, purpose)                 appends one JSON line {run_seed, purpose, time}
        .used() -> set[int]                     every run seed ever added (read back from the file)
    check_fresh(run_seed, register, fixed=()) -> None   raises SeedReused if the run seed is in the register or
                                                among the fast tests' fixed seeds
"""
from __future__ import annotations

import pytest


def test_derive_is_deterministic_and_separates_names():
    from vespasian.calc.seeds import derive

    assert derive(123, "3.14a") == derive(123, "3.14a")
    assert derive(123, "3.14a") != derive(123, "3.2a")
    assert derive(123, "3.14a") != derive(124, "3.14a")
    for name in ("3.14a", "3.2a", "3.11a", "3.7"):
        assert 0 <= derive(987654321, name) < 2**32


def test_fresh_run_seed_is_a_large_integer():
    from vespasian.calc.seeds import fresh_run_seed

    a, b = fresh_run_seed(), fresh_run_seed()
    assert isinstance(a, int) and 0 <= a < 2**63
    assert a != b


def test_register_persists_and_formal_reuse_is_refused(tmp_path):
    from vespasian.calc.seeds import SeedRegister, SeedReused, check_fresh

    path = tmp_path / "seeds-dev.jsonl"
    reg = SeedRegister(path)
    reg.add(1111, "dev 3.14a")
    reg.add(2222, "dev 3.2a")
    again = SeedRegister(path)
    assert again.used() == {1111, 2222}
    with pytest.raises(SeedReused):
        check_fresh(1111, again)
    with pytest.raises(SeedReused):
        check_fresh(5, again, fixed=(5, 7))
    check_fresh(3333, again, fixed=(5, 7))  # fresh: no error
