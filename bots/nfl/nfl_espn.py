#!/usr/bin/env python3
"""nfl_espn.py — schedule and live scores, including preseason.

nflverse carries NO preseason at all (verified 2026-08-14: `load_schedules()`
game_type is REG/WC/DIV/CON/SB and nothing else, and player stats only go
REG/POST). So anything before Week 1 has to come from somewhere else, and
ESPN's public scoreboard JSON is the only free source that has it.

seasontype: 1 = preseason, 2 = regular, 3 = postseason.

This is an unofficial endpoint. Everything here fails soft: no network, a
schema change, a 500 — the caller gets an empty list and the bot falls back
to nflverse for the regular season. Nothing on the site is allowed to depend
on ESPN being up.
"""
from __future__ import annotations
import datetime as dt
from typing import Any

import requests

SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
TIMEOUT = 30

# nflverse abbreviations differ from ESPN's in three places.
FIX = {"WSH": "WAS", "LAR": "LA", "JAX": "JAX"}


def _abbr(x: str) -> str:
    return FIX.get(x, x)


def fetch(seasontype: int = 1, week: int | None = None,
          year: int | None = None) -> list[dict[str, Any]]:
    """Games for a scoreboard slice. Returns [] on any failure, never raises."""
    params: dict[str, Any] = {"seasontype": seasontype, "limit": 100}
    if year:
        params["dates"] = year
    if week:
        params["week"] = week
    try:
        r = requests.get(SCOREBOARD, params=params, timeout=TIMEOUT)
        if not r.ok:
            return []
        payload = r.json()
    except Exception:
        return []

    out = []
    for ev in payload.get("events", []):
        try:
            comp = ev["competitions"][0]
            sides = {c["homeAway"]: c for c in comp["competitors"]}
            home, away = sides["home"], sides["away"]
            status = ev.get("status", {}).get("type", {})
            out.append({
                "game_id": str(ev.get("id")),
                "kickoff": ev.get("date"),
                "home": _abbr(home["team"]["abbreviation"]),
                "away": _abbr(away["team"]["abbreviation"]),
                "home_name": home["team"].get("displayName"),
                "away_name": away["team"].get("displayName"),
                "home_score": int(home.get("score") or 0),
                "away_score": int(away.get("score") or 0),
                "state": status.get("state"),          # pre | in | post
                "detail": status.get("shortDetail"),
                "completed": bool(status.get("completed")),
                "venue": comp.get("venue", {}).get("fullName"),
                "indoors": bool(comp.get("venue", {}).get("indoor")),
                "week": (payload.get("week") or {}).get("number"),
                "season_type": seasontype,
                "source": "espn",
            })
        except Exception:
            continue
    return out


def current_week(year: int | None = None) -> int | None:
    """The regular-season week ESPN's scoreboard is on RIGHT NOW, or None.

    Asked with no week, the scoreboard answers for the current week and says
    which one in its top-level `week.number`. It rolls to the next week on
    Tuesday, which is the same day the bot's weekly spine opens -- so the
    Tuesday build and the Monday-night grade see different numbers, and both
    are right. (2026-09-05: the scheduled workflow never passed --week, so in
    `week` mode nfl_bot.py built a slate labelled "Week None" out of the whole
    season's schedule and nfl_results.py exited before grading anything. This
    is what both read instead.)
    """
    # NO `dates` AND NO `seasontype` -- verified against the live endpoint on
    # 2026-09-05. Asked with dates=2026&seasontype=2 and no week, ESPN answers
    # week 18 and a game from January (the 2025 season's last week is in
    # calendar 2026). Asked plainly it answers the week it is on: week 1, with
    # the Sep 10 opener as its first event. The year is only used to refuse an
    # answer from a different season, and the event's own season type refuses
    # a preseason or playoff week.
    try:
        r = requests.get(SCOREBOARD, params={"limit": 1}, timeout=TIMEOUT)
        if not r.ok:
            return None
        payload = r.json()
        n = (payload.get("week") or {}).get("number")
        ev = (payload.get("events") or [{}])[0]
        season = ev.get("season") or {}
        if not n or int(season.get("type") or 0) != 2:
            return None
        if year and int(season.get("year") or 0) not in (0, int(year)):
            return None
        return int(n)
    except Exception:
        return None


# ESPN's own calendar (read 2026-09-05): Week 1 is Sep 6-15, Week 2 opens
# Sep 16 (Wed 07:00Z, i.e. Tue midnight Phoenix). The fallback only matters
# when ESPN is unreachable, and it must roll on the same day ESPN does or a
# Tuesday build would grade the wrong week. Anchor on the first Wednesday.
SEASON_OPEN = {2026: dt.date(2026, 9, 9)}


def week_from_date(year: int, today: dt.date | None = None) -> int:
    today = today or dt.date.today()
    start = SEASON_OPEN.get(year, dt.date(year, 9, 8))
    return max(1, min(18, (today - start).days // 7 + 1))


def resolve_week(year: int, asked: int | None) -> int:
    """--week if given, else ESPN's current week, else the calendar."""
    if asked:
        return int(asked)
    w = current_week(year)
    if w:
        print(f"  week {w} (ESPN's current week)")
        return w
    w = week_from_date(year)
    print(f"  week {w} (from the calendar -- ESPN unreachable)")
    return w


def scoring_plays(game_id: str) -> list[dict[str, Any]]:
    """Who scored, for the live wire. Empty on any failure."""
    url = ("https://site.api.espn.com/apis/site/v2/sports/football/nfl/summary"
           f"?event={game_id}")
    try:
        r = requests.get(url, timeout=TIMEOUT)
        if not r.ok:
            return []
        data = r.json()
    except Exception:
        return []
    out = []
    for p in data.get("scoringPlays", []):
        out.append({
            "quarter": (p.get("period") or {}).get("number"),
            "clock": (p.get("clock") or {}).get("displayValue"),
            "team": _abbr(((p.get("team") or {}).get("abbreviation")) or ""),
            "type": (p.get("scoringType") or {}).get("displayName"),
            "text": p.get("text"),
            "away_score": p.get("awayScore"),
            "home_score": p.get("homeScore"),
        })
    return out


# ── box scores, so preseason can be graded at all ────────────────────────────
#
# The stat lines come back as parallel `labels` and `stats` arrays per athlete,
# grouped by category. PARSED BY LABEL, NEVER BY INDEX: ESPN reorders and adds
# columns without notice, and a fixed offset would silently start reading
# rushing average as rushing yards rather than failing loudly.
#
# The keys emitted here are nflverse's, not ESPN's, so the same OUTCOME
# expressions the backtest grades on apply unchanged to a preseason line.
_WANT = {
    "passing":   {"YDS": "passing_yards"},
    "rushing":   {"CAR": "carries", "YDS": "rushing_yards", "TD": "rushing_tds"},
    "receiving": {"REC": "receptions", "YDS": "receiving_yards", "TD": "receiving_tds"},
    "kicking":   {"XP": "_xp", "FG": "_fg"},
}
_STATS = ("passing_yards", "carries", "rushing_yards", "rushing_tds",
          "receptions", "receiving_yards", "receiving_tds", "fg_made", "pat_made")


def _num(v: Any) -> float:
    try:
        return float(str(v).strip())
    except Exception:
        return 0.0


def _made(v: Any) -> float:
    """ESPN publishes kicking as MADE/ATT ("2/3"). Only made counts."""
    s = str(v or "")
    return _num(s.split("/")[0]) if "/" in s else _num(s)


def box_score(game_id: str) -> list[dict[str, Any]]:
    """Per-player stat lines for one game, in nflverse column names.

    Returns [] on any failure — the grader treats an unreachable game as
    ungraded, never as a slate of zeros.
    """
    url = ("https://site.api.espn.com/apis/site/v2/sports/football/nfl/summary"
           f"?event={game_id}")
    try:
        r = requests.get(url, timeout=TIMEOUT)
        if not r.ok:
            return []
        data = r.json()
    except Exception:
        return []

    rows: dict[str, dict[str, Any]] = {}
    for team_blk in ((data.get("boxscore") or {}).get("players") or []):
        team = _abbr(((team_blk.get("team") or {}).get("abbreviation")) or "")
        for cat in (team_blk.get("statistics") or []):
            want = _WANT.get(str(cat.get("name") or "").lower())
            if not want:
                continue
            labels = [str(x).upper() for x in (cat.get("labels") or [])]
            idx = {lab: i for i, lab in enumerate(labels)}
            for a in (cat.get("athletes") or []):
                ath = a.get("athlete") or {}
                eid = str(ath.get("id") or "")
                if not eid:
                    continue
                row = rows.setdefault(eid, {
                    "espn_id": eid,
                    "name": ath.get("displayName") or "",
                    "team": team,
                    **{k: 0.0 for k in _STATS},
                })
                stats = a.get("stats") or []
                for lab, col in want.items():
                    i = idx.get(lab)
                    if i is None or i >= len(stats):
                        continue
                    if col == "_xp":
                        row["pat_made"] = _made(stats[i])
                    elif col == "_fg":
                        row["fg_made"] = _made(stats[i])
                    else:
                        row[col] = _num(stats[i])
    return list(rows.values())


def slate_for(date: dt.date, year: int | None = None) -> list[dict[str, Any]]:
    """Every game on a given calendar date, preseason or regular."""
    year = year or date.year
    games: list[dict[str, Any]] = []
    for st in (1, 2, 3):
        games.extend(fetch(seasontype=st, year=year))
    want = date.isoformat()
    return [g for g in games if str(g.get("kickoff", ""))[:10] == want]


if __name__ == "__main__":
    import json
    import sys
    d = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date.today()
    print(json.dumps(slate_for(d), indent=2)[:3000])
