"""Open-sheet inputs are V1's, byte for byte (docs/v2-plan.md 1.9 and W7): the 5,000 decisions of the V1 fixture, encoded
again by the Rust and the Python encoder of schema version 2, have the hashes stored before the schema changed."""
from tests.v2 import make_v1_fixture as fx
from tests.v2.test_schema2 import rust_equals_python


def test_all_5000_open_sheet_positions_are_v1s_with_both_encoders():
    f = fx.load()
    assert f["source"]["schema_version"] == 1 and len(f["positions"]) == 5000
    r = fx.compare(f, python=True)
    assert r == {"compared": 5000, "rust_differ": [], "python_differ": [], "games_differ": {}}


def test_rust_equals_python_on_open_sheets():
    """The open part of the 20,000 decisions of test_schema2.py's comparison, on games of their own."""
    rust_equals_python("open", 9400, 7102)
