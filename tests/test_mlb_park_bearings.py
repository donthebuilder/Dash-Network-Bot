#!/usr/bin/env python3
"""PARK_CF_BEARING, pinned (2026-12-25): the compass direction from home plate to center field at every park.

The numbers are the league's own venue record (statsapi.mlb.com venues, location.azimuthAngle). The table they replaced was
more than 45 degrees off at 18 of 27 parks, so "out" was often "in". A change here must be a club changing parks.
"""
import os
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path[:0] = [ROOT, os.path.join(ROOT, "bots")]
from mlb_dashboard import PARK_CF_BEARING, wind_direction_vs_park   # noqa: E402
from model_registry import MODEL_VERSIONS                           # noqa: E402

LEAGUE = {"ARI": 0, "ATH": 46, "ATL": 145, "BAL": 31, "BOS": 45, "CHC": 37, "CIN": 122, "CLE": 0, "COL": 4, "CWS": 127,
          "DET": 150, "HOU": 343, "KC": 46, "LAA": 44, "LAD": 26, "MIA": 128, "MIL": 129, "MIN": 129, "NYM": 13, "NYY": 75,
          "PHI": 9, "PIT": 116, "SD": 0, "SEA": 49, "SF": 85, "STL": 62, "TB": 359, "TEX": 30, "TOR": 345, "WSH": 28}
bad = [f"{t}: table {PARK_CF_BEARING.get(t)}, league {v}" for t, v in LEAGUE.items() if PARK_CF_BEARING.get(t) != v]
if set(PARK_CF_BEARING) != set(LEAGUE):
    bad.append(f"clubs differ: {set(PARK_CF_BEARING) ^ set(LEAGUE)}")
for t, cf in LEAGUE.items():
    # wind is named by where it comes FROM: from behind home plate it blows out, from center field it blows in
    if wind_direction_vs_park((cf + 180) % 360, t) != ("out to CF", 0.06):
        bad.append(f"{t}: wind from behind the plate is not 'out'")
    if wind_direction_vs_park(cf, t) != ("in from CF", -0.06):
        bad.append(f"{t}: wind from center is not 'in'")
# San Francisco's usual wind is from the west: out to center there, and the old table called it across
if wind_direction_vs_park(265, "SF")[0] != "out to CF":
    bad.append("SF: a west wind blows out")
if (MODEL_VERSIONS["hr"], MODEL_VERSIONS["top_board"], MODEL_VERSIONS["overall"]) != ("mlb_hr_v7", "mlb_top_v3", "mlb_overall_v3"):
    bad.append("the versions that read the wind did not move")
if bad:
    print("\n".join(bad)); sys.exit(1)
print("park bearings: 30 parks pinned to the league's directions")
