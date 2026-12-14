"""td_one (nfl_td_one_v1): the absence terms find the right fill-in, and the one number is a probability in the blend's order."""
import sys
from pathlib import Path

import polars as pl

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "bots" / "nfl"), str(ROOT / "bots")]
import td_one  # noqa: E402


def _touches():
    """Weeks 1-4 of one club: an every-down back who will sit (RB1), a like-for-like backup (RB2) and a deep receiver (WR1),
    plus a second club so the league standardization has spread."""
    rows = []
    for w in range(1, 5):
        rows += [{"player_id": "RB1", "team": "AAA", "week": w, "rush": 1, "out_rush": i % 2, "ay": None, "rz": int(i < 4), "yac": None} for i in range(18)]
        rows += [{"player_id": "RB1", "team": "AAA", "week": w, "rush": 0, "out_rush": 0, "ay": -1.0, "rz": 0, "yac": 6.0} for _ in range(3)]
        rows += [{"player_id": "RB2", "team": "AAA", "week": w, "rush": 1, "out_rush": i % 2, "ay": None, "rz": int(i < 1), "yac": None} for i in range(6)]
        rows += [{"player_id": "RB2", "team": "AAA", "week": w, "rush": 0, "out_rush": 0, "ay": -1.0, "rz": 0, "yac": 5.0}]
        rows += [{"player_id": "WR1", "team": "AAA", "week": w, "rush": 0, "out_rush": 0, "ay": 16.0, "rz": int(i < 1), "yac": 3.0} for i in range(8)]
        rows += [{"player_id": "WR9", "team": "BBB", "week": w, "rush": 0, "out_rush": 0, "ay": 9.0, "rz": 0, "yac": 4.0} for _ in range(7)]
        rows += [{"player_id": "RB9", "team": "BBB", "week": w, "rush": 1, "out_rush": 0, "ay": None, "rz": 1, "yac": None} for _ in range(12)]
    return pl.DataFrame(rows, schema={"player_id": pl.Utf8, "team": pl.Utf8, "week": pl.Int32, "rush": pl.Int32, "out_rush": pl.Int8,
                                      "ay": pl.Float64, "rz": pl.Int8, "yac": pl.Float64})


def test_backup_back_inherits_when_the_starter_sits():
    tch = _touches()
    here = pl.DataFrame({"player_id": ["RB2", "WR1"], "team": ["AAA", "AAA"], "position": ["RB", "WR"]})
    gone = pl.DataFrame({"player_id": ["RB1"], "team": ["AAA"], "position": ["RB"]})
    ab = {r["player_id"]: r for r in td_one.absence_rows(tch, here, gone, 5).iter_rows(named=True)}
    assert ab["RB2"]["sub_next"] == 1.0 and ab["WR1"]["sub_next"] == 0.0
    assert ab["RB2"]["sub_sim"] > ab["WR1"]["sub_sim"]
    assert ab["RB2"]["next_inherit_rz"] == ab["RB2"]["sub_next"] * 4.0      # RB1's 4 red-zone looks a game


def test_a_bench_player_who_sits_changes_nothing():
    tch = _touches()
    here = pl.DataFrame({"player_id": ["RB1", "WR1"], "team": ["AAA", "AAA"], "position": ["RB", "WR"]})
    gone = pl.DataFrame({"player_id": ["RB2"], "team": ["AAA"], "position": ["RB"]})     # 7 touches a game: not a regular
    assert td_one.absence_rows(tch, here, gone, 5).height == 0


def test_one_number_keeps_the_blend_order_and_is_a_probability():
    feats = ["f_xtd", "RB"]
    model = {"features": feats, "mu": [0.0, 0.0], "sd": [1.0, 1.0], "intercept": 0.0, "weights": [1.0, 0.0], "mix": 0.5,
             "platt": {"a": -2.4, "b_rank": 1.5, "b_stretch": 0.5}}
    d = pl.DataFrame({"player_id": [f"p{i}" for i in range(40)], "position": ["RB"] * 40,
                      "f_xtd": [i / 10 for i in range(40)], "v2": [float(i) for i in range(40)]})
    out = td_one.one_pct(model, d).sort("f_xtd")
    p = out["td_pct"].to_list()
    assert all(0.0 < x < 1.0 for x in p)
    assert p == sorted(p)                         # both inputs agree here, so the number must rise with them
    assert p[-1] > 0.5 > p[0]                     # the stretch lets the top clear the old ~51% ceiling
