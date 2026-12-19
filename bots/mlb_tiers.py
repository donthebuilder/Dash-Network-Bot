#!/usr/bin/env python3
"""mlb_tiers.py -- BASEBALL'S WHOLE-BOARD TIERS, the bot's side (Donovan, 2026-12-18/19: "make sure we're looking at the whole board ... all of the
people in the rotations and different aspects of the game ... building those gated systems and tier systems"; the site repo's
claude/BASEBALL-DEEP-DIVE-2026-12-19.md, every starter in all 2,430 games of 2026).

ONE VOICE WITH THE SITE. The site's lib/mlb/tiers.js holds the rule; this file is the SAME rule in Python. tests/fixtures/mlb_tier_cases.json is
BYTE-IDENTICAL to the site's scripts/fixtures/mlb-tier-cases.json (sha256 pinned in both); each repo runs every case through its own code
(tests/test_mlb_tiers.py here, scripts/check-mlb-tiers.mjs there). A part or a cutoff changes in BOTH repos in the same sitting, the site first.

THE INPUTS (one hitter's pregame numbers; never the game's own; every cutoff was read off the 2026 season, in-sample: judge on games after 2026-12-19):
  spot      lineup spot 1..9          o_hr     power (HR + 100 x .0454) / (batted balls + 100), all regular-season batted balls 2024 on
  bl_hh     hard-hit rate (shrunk)    b_avg    batting average (shrunk)       b_k    strikeout rate (shrunk)
  p_k, p_h, p_gb   the opposing STARTER's K rate, hits per batter faced, ground-ball share (shrunk)
  opp_rapg  opposing team's runs allowed a game (unknown before 10 games)      park_pre  venue HR a game (unknown before 30 games)
  m_hr, mix_real   the pitch-type matchup number and whether a real pitch mix was read (passes when mix_real and m_hr >= o_hr)
  (bots/mlb_tier_inputs.py builds them.) An UNKNOWN (None) never passes a part.

THE TIERS (hit rates of 2026 starters; lane records in MLB_TIER_RECORDS):
  HR   tier 1 power >= .055, hard-hit >= .44, spot <= 5, starter K < .25, park >= 2.3, matchup passes; tier 2 passes power, hard-hit, spot and
       fails EXACTLY ONE of starter K, park, matchup.            order inside a team: highest o_hr, then the lower p_gb
  HIT  tier 1 avg >= .255, spot <= 5, batter K < .20, starter K < .25, starter hits >= .21, opp runs >= 4.2; tier 2 passes avg and spot and fails
       exactly one of batter K, starter K, starter hits, opp runs.   order: highest b_avg
  HRR  tier 1 avg >= .255, spot <= 4, starter K < .25, starter hits >= .21, opp runs >= 4.4; tier 2 passes avg, spot, starter K and fails exactly
       one of starter hits, opp runs.                       order: lowest spot, then highest b_avg
  TB   tier 1 hard-hit >= .46, spot <= 4, starter K < .25, starter GB < .44, starter hits >= .21; tier 2 hard-hit >= .44, spot <= 5, starter K
       < .25, starter GB < .44 (it reads no starter-hits part).    order: highest bl_hh
A lane's pick for a TEAM in a GAME is the best tier-1 man, else the best tier-2 man, else NOBODY (the ladder rule: no gate-less fallback). Ties by
id. Baseball has no regular-season price on file, so these are hit rates, not returns: the Card plays no baseball until April's prices set a band.

Pure. No reads, no network.
"""
from __future__ import annotations

import math

RULE = "mlb-tier-picks-v1"
MLB_LANES = ("HR", "HIT", "HRR", "TB")

# the measured records: lane -> tier -> (hits, n, one-a-team (hits, n) or None), from the 2026 deep dive
MLB_TIER_RECORDS = {
    "HR": {1: (398, 1853, (295, 1319)), 2: (555, 3117, None)},
    "HIT": {1: (2028, 2909, (1159, 1656)), 2: (3024, 4527, None)},
    "HRR": {1: (2138, 3918, (907, 1609)), 2: (1813, 3472, None)},
    "TB": {1: (1302, 2910, (788, 1742)), 2: (1319, 3206, None)},
}


def num(v):
    """A finite number or None ('', None, NaN, booleans-as-strings, junk are all unknown)."""
    if v is None or isinstance(v, bool) or v == "":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _lt(v, c):
    f = num(v)
    return f is not None and f < c


def _ge(v, c):
    f = num(v)
    return f is not None and f >= c


def _le(v, c):
    f = num(v)
    return f is not None and f <= c


def _matchup_passes(x) -> bool:
    return x.get("mix_real") is True and num(x.get("m_hr")) is not None and num(x.get("o_hr")) is not None and num(x["m_hr"]) >= num(x["o_hr"])


def parts_of(x) -> dict:
    """Each lane's parts as {name: passed}; an unknown input fails its part."""
    g = x.get
    return {
        "HR": {"power": _ge(g("o_hr"), 0.055), "hardhit": _ge(g("bl_hh"), 0.44), "spot": _le(g("spot"), 5), "starter_k": _lt(g("p_k"), 0.25),
               "park": _ge(g("park_pre"), 2.3), "matchup": _matchup_passes(x)},
        "HIT": {"avg": _ge(g("b_avg"), 0.255), "spot": _le(g("spot"), 5), "batter_k": _lt(g("b_k"), 0.20), "starter_k": _lt(g("p_k"), 0.25),
                "starter_hits": _ge(g("p_h"), 0.21), "opp_runs": _ge(g("opp_rapg"), 4.2)},
        "HRR": {"avg": _ge(g("b_avg"), 0.255), "spot": _le(g("spot"), 4), "starter_k": _lt(g("p_k"), 0.25), "starter_hits": _ge(g("p_h"), 0.21),
                "opp_runs": _ge(g("opp_rapg"), 4.4)},
        "TB": {"hardhit": _ge(g("bl_hh"), 0.46), "spot": _le(g("spot"), 4), "starter_k": _lt(g("p_k"), 0.25), "starter_air": _lt(g("p_gb"), 0.44),
               "starter_hits": _ge(g("p_h"), 0.21)},
    }


# the parts a tier 2 man may fail (exactly one of these) and the parts he must pass
SOFT = {"HR": ("starter_k", "park", "matchup"), "HIT": ("batter_k", "starter_k", "starter_hits", "opp_runs"), "HRR": ("starter_hits", "opp_runs")}
MUST = {"HR": ("power", "hardhit", "spot"), "HIT": ("avg", "spot"), "HRR": ("avg", "spot", "starter_k")}


def tier_in(lane, x):
    """One hitter's tier in one lane: (1 | 2 | None, [failed parts]). Pure."""
    x = x or {}
    p = parts_of(x).get(lane)
    if p is None:
        return None, []
    failed = [k for k, ok in p.items() if not ok]
    if not failed:
        return 1, failed
    if lane == "TB":
        t2 = _ge(x.get("bl_hh"), 0.44) and _le(x.get("spot"), 5) and _lt(x.get("p_k"), 0.25) and _lt(x.get("p_gb"), 0.44)
        return (2 if t2 else None), failed
    if len(failed) == 1 and all(p[k] for k in MUST[lane]) and failed[0] in SOFT[lane]:
        return 2, failed
    return None, failed


def tiers_of(x) -> dict:
    """{ 'HR': 1|2|None, 'HIT', 'HRR', 'TB' } for one hitter."""
    return {lane: tier_in(lane, x)[0] for lane in MLB_LANES}


def _o(v, d):
    f = num(v)
    return d if f is None else f


# the order inside a team in a lane (a sort key; smaller first): the best tier first, then the lane's own key, then the id
_KEY = {
    "HR": lambda m: (-_o(m.get("o_hr"), -1.0), _o(m.get("p_gb"), 9.0)),
    "HIT": lambda m: (-_o(m.get("b_avg"), -1.0),),
    "HRR": lambda m: (_o(m.get("spot"), 99.0), -_o(m.get("b_avg"), -1.0)),
    "TB": lambda m: (-_o(m.get("bl_hh"), -1.0),),
}


def team_picks(rows) -> list:
    """ONE PICK A TEAM A LANE. `rows` = [{id, team, game, ...inputs}]. For each (game, team) and lane the best tier-1 man, else the best tier-2 man,
    else nobody. -> [{id, team, game, lane, tier}], teams in input order, lanes HR, HIT, HRR, TB. A man may hold two lanes. Ties by id, so the
    answer never depends on the order the rows came in. Rows with no id or team are skipped."""
    out, keys, by = [], [], {}
    for r in rows or []:
        if not isinstance(r, dict) or r.get("id") is None or r.get("team") is None:
            continue
        k = (r.get("game") if r.get("game") is not None else "", r["team"])
        if k not in by:
            by[k] = []
            keys.append(k)
        by[k].append(r)
    for k in keys:
        men = by[k]
        for lane in MLB_LANES:
            cand = [(t, m) for m in men for t in [tier_in(lane, m)[0]] if t is not None]
            if not cand:
                continue
            cand.sort(key=lambda c: (c[0],) + _KEY[lane](c[1]) + (str(c[1]["id"]),))
            t, m = cand[0]
            out.append({"id": str(m["id"]), "team": m["team"], "game": m.get("game"), "lane": lane, "tier": t})
    return out
