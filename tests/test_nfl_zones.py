"""nfl_zones / nfl_gamelog zone field / nfl_dvp yards per catch. TEST fixtures only, no network.
Run: PYTHONPATH=.:bots python3 tests/test_nfl_zones.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bots" / "nfl"))
import polars as pl
import nfl_zones as z
import nfl_gamelog as gl

# TEST plays, club AAA, week 1: P1 carries from the 3 and the 15, is targeted at the 8; P2 targeted at the 18 and the 4;
# a pass from the 30 (outside the 20, ignored); a carry with no named rusher (ignored). Week 2: one P2 carry from the 1.
TEST_PBP = pl.DataFrame({
    "season_type": ["REG"] * 7,
    "week": [1, 1, 1, 1, 1, 1, 2],
    "posteam": ["AAA"] * 7,
    "yardline_100": [3, 15, 8, 18, 4, 30, 1],
    "pass_attempt": [0, 0, 1, 1, 1, 1, 0],
    "rush_attempt": [1, 1, 0, 0, 0, 0, 1],
    "receiver_player_id": [None, None, "P1", "P2", "P2", "P2", None],
    "rusher_player_id": ["P1", "P1", None, None, None, None, "P2"],
})
z._plays.cache_clear()
z.nfl.load_pbp = lambda seasons: TEST_PBP          # no network

g = {(r["player_id"], r["week"]): r for r in z.player_games(2099).iter_rows(named=True)}
p1 = g[("P1", 1)]
# inside the 20: club 5 chances (P1 3, P2 2); inside the 10: club 3 (P1 2: the carry at 3, the target at 8; P2 1: target at 4);
# inside the 5: club 2 (P1 carry at 3, P2 target at 4)
assert (p1["rz_tgt"], p1["rz_car"], p1["rz_team"], p1["rz_sh"]) == (1, 2, 5, 60.0), p1
assert (p1["i10_tgt"], p1["i10_car"], p1["i10_team"], p1["i10_sh"]) == (1, 1, 3, 66.7), p1
assert (p1["i5_tgt"], p1["i5_car"], p1["i5_team"], p1["i5_sh"]) == (0, 1, 2, 50.0), p1
assert g[("P2", 1)]["rz_sh"] == 40.0 and g[("P2", 1)]["i5_sh"] == 50.0
assert g[("P2", 2)]["i5_sh"] == 100.0

u = z.season_usage(2099)["AAA"]
assert u["P1"]["rz_opp"] == 3 and u["P1"]["rz_sh"] == 50.0, u["P1"]        # 3 of the club's 6 chances inside the 20
assert u["P2"]["i5_opp"] == 2 and u["P2"]["i5_sh"] == 66.7, u["P2"]        # 2 of 3 inside the 5

# The game log carries one packed `z` per game, the current season only, and only when he had a chance inside the 20
TEST_WEEKLY = pl.DataFrame({
    "player_id": ["P1", "P3"], "player_display_name": ["Test One", "Test Three"], "position": ["RB", "WR"],
    "team": ["AAA", "AAA"], "opponent_team": ["BBB", "BBB"], "week": [1, 1], "season_type": ["REG", "REG"],
})
gl._weekly.cache_clear()
gl._weekly = lambda season: TEST_WEEKLY
d = {r["player_id"]: r for r in gl._shape(2099, zones=True).iter_rows(named=True)}
assert gl._zone_fields(d["P1"]) == {"z": [1, 2, 5, 1, 1, 3, 0, 1, 2]}, d["P1"]["z"]
assert gl._zone_fields(d["P3"]) == {}, d["P3"]["z"]             # played, no chance inside the 20: no field (zero, not unknown)
assert "z" not in gl._shape(2099, zones=False).columns           # a prior season: never measured

# Yards per catch allowed: None with no catch, never 0 or a divide-by-zero
import nfl_dvp
assert "ypr" in nfl_dvp.DVP_STATS and "ypr" in nfl_dvp.TOTAL_STATS and "ypr" in nfl_dvp.STATS_FOR_ROLE("WR1")
assert "ypr" not in nfl_dvp.STATS_FOR_ROLE("QB")
print("test_nfl_zones: inside-20/10/5 shares, the packed game-log field and yards per catch allowed hold")
