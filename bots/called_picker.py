#!/usr/bin/env python3
"""called_picker.py -- THE ONE PICKER, the bot's side (Donovan, 2026-12-18: "each lane has its own called pick"; "make sure that the bot is
updated like this too for each sport, so we don't have anything wrong").

ONE VOICE WITH THE SITE. The site's lib/calledPicker.js holds the rule: THE BOARD ranks every man in each lane; each TEAM has ONE called pick in
each LANE; a play is a called pick. This file is the same rule in Python: the switch date, each sport's lane folds (lane words that are one lane)
and one pick a team a lane. tests/fixtures/picker_cases.json is BYTE-IDENTICAL to the site's scripts/fixtures/picker-cases.json, and each repo
runs every case through its own code (tests/test_called_picker.py here, scripts/check-picker-cases.mjs there). A case changes in BOTH repos in the
same sitting, the site first.

WHERE THE BOT CALLS A MAN, AND WHAT EACH PLACE DOES:
  football game calls   bots/nfl/nfl_game_calls.py: already one man a club (TOP / TD), score floor 67.5 (67.0 for games
                        dated 2026-12-29 or later).
  football pick card    bots/nfl/nfl_picks.py: a five-rung ladder a market across the slate. FROM WEEK 16 OF 2026 a club holds ONE rung in a market
                        (CARD_RULE below); the next man by score takes the rung a club's second man would have held. Earlier weeks build and
                        rebuild exactly as they were (card_one_a_club).
  hockey, basketball    the bot calls nobody: nhl_live / nba_live publish numbers only; the site's tiers and gates pick the called men. Hockey has FOUR
                        lanes on the site (POINTS, ASSISTS, 2+ POINTS from games dated 2026-12-20, GOAL): "2+ POINTS" is its own lane word, so it needs no
                        fold (the rule here is lane-agnostic: one pick a team a lane); the shared case table holds a case for it.
  baseball              bots/mlb_dashboard.py build_game_pick_role_map is still one man a GAME a role (TOP and HR can both be one club's; HIT and
                        HRR leave the other club with nobody) and is what runs. THE ONE-PICK-A-CLUB-A-LANE MAP IS BUILT AND OFF (2026-12-19):
                        build_team_lane_role_map (bots/mlb_dashboard.py) over the whole-board tiers (bots/mlb_tiers.py, inputs bots/mlb_tier_inputs.py),
                        MLB_TIER_PICKS=on, model mlb_pickmap_v5_tiers; it is mlb_tiers.team_picks, the same one-a-team-a-lane rule as team_lane_picks
                        below (MLB_ROLE_LANE is its role -> lane table). See docs/MODELS.md.

Pure. No reads, no network.
"""
from __future__ import annotations

PICKER_ON = True
PICKER_FROM = "2026-12-19"   # games dated on or after this (the game's own Eastern date)
RULE = "called-picker-v1"

# lane words that are ONE lane (the site's PICKER_SPORTS `words`): football's three touchdown words, baseball's TOP and HR (one home-run bet)
LANE_FOLDS = {
    "nhl": {},
    "nba": {},
    "nfl": {"Anytime TD": "TD", "TD game call": "TD", "TOP game call": "TD"},
    "mlb": {"TOP HR": "HR", "HIT 1+": "HIT", "H+R+RBI 2+": "HRR", "TB 2+": "TB"},
}

# BASEBALL: the role the board stamps -> the lane it is a pick in. TOP and HR are one lane; WATCH and TOP15 are not calls.
MLB_ROLE_LANE = {"TOP": "HR", "HR": "HR", "HIT": "HIT", "HRR": "HRR", "CONTACT": "TB"}

# THE FOOTBALL PICK CARD: one rung a club a market, from this season and week on
CARD_RULE = "card-one-a-club-v1"
CARD_FROM = (2026, 16)   # the games of Dec 24 on; first set to 17 on the wrong belief that 16 was the live week (the live week on 12-18 was 15)


def _txt(v) -> str:
    return "" if v is None else str(v).strip()


def picker_on(day) -> bool:
    """Is the one picker the rule for a game dated `day` (YYYY-MM-DD)? No date = no."""
    return bool(PICKER_ON and day and str(day)[:10] >= PICKER_FROM)


def lane_key(sport: str, word) -> str:
    """The lane a lane word belongs to; a word no fold names is its own lane (football's pick-card labels)."""
    w = _txt(word)
    return (LANE_FOLDS.get(sport) or {}).get(w, w)


def team_lane_picks(entries: list, sport: str | None = None) -> list:
    """ONE A TEAM A LANE. `entries` = one row a man a lane ({id, team, game, lane}), best first inside a team and lane. The first row of each
    (game, team, lane) stays; a row with no id or no lane is never a pick. A man may hold two lanes."""
    seen, out = set(), []
    for e in entries or []:
        if not e or e.get("id") is None or not _txt(e.get("lane")):
            continue
        k = (_txt(e.get("game")), _txt(e.get("team")), lane_key(sport, e.get("lane")) if sport else _txt(e.get("lane")))
        if k in seen:
            continue
        seen.add(k)
        out.append(e)
    return out


def card_one_a_club(season, week) -> bool:
    """Does this week's football pick card hold one rung a club a market? False for every week before CARD_FROM, so an old week rebuilds as it was."""
    try:
        return bool(PICKER_ON) and (int(season), int(week)) >= CARD_FROM
    except (TypeError, ValueError):
        return False


def one_a_club(rows: list, team_of=lambda r: r.get("team")) -> list:
    """`rows` in rank order -> the same order with only each club's first row. A row with no club is kept (it cannot be said to share one)."""
    seen, out = set(), []
    for r in rows or []:
        t = _txt(team_of(r))
        if t and t in seen:
            continue
        if t:
            seen.add(t)
        out.append(r)
    return out
