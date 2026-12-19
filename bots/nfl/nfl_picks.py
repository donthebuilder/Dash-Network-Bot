#!/usr/bin/env python3
"""nfl_picks.py — the weekly pick card.

2026-08-15, Donovan: "we dont even have any dedicated picjk style for football
we acan figure that out right nwo aswell."

WHY A LADDER AND NOT PER-GAME SLOTS. The MLB side designates one hitter per
category per game, and that shape is right for baseball: park and pitcher are
game-anchored effects, so "the best HR play in THIS game" is a real question.
Football props don't work that way. Nobody asks who the best play in Bills-Jets
is; they ask who the best TD plays of the week are, and they shop the whole
slate. Per-game slots would also mean 7 markets x 16 games = 112 designations,
almost all of them without conviction behind them.

So: one ranked ladder per market, DEPTH deep, across the whole slate. Five a
week per market is enough volume that a record actually accumulates over a
season, and shallow enough that #5 still means something.

Each rung is independently gradeable against that market's own bar, which is
what makes the ladder work as a head-to-head surface too: contest rung 3, and
your man is scored on the same bar against the man he replaced.

WHAT THE CARD SAYS ABOUT ITSELF. Every market carries its measured hit rate and
its edge over a form-only baseline, both out of sample, both measured AT THIS
DEPTH (see card_edges() in export_report.py — the edge at 5 is not the edge at
15). As of the 2024 out-of-sample season NOT ONE of the seven markets has an
edge distinguishable from zero: ninety picks a market, standard errors of 5-7
points, every z between -0.3 and +0.7. The card says so on every market rather
than quietly ranking them as though the differences were real.

The hit rates ARE real and are the useful number: the top five rush-attempt
plays cleared 12+ carries 86.7% of the time. That is worth knowing even though
"the model beats picking by recent form" is not yet demonstrated.
"""
from __future__ import annotations

from nfl_scoring import MODELS

# ONE VOICE WITH THE SITE (2026-11-27): a rung is a man who plays. bots/availability.py is the same rule as the site's lib/calledAvailability.js.
import sys
from pathlib import Path as _Path
sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))
import availability  # noqa: E402
import called_picker  # noqa: E402

DEPTH = 5

# Same ladder as lib/nfl/theme.js gradeFor(). Kept here so the published card
# carries the letter and the site never has to re-derive it from the number.
def _grade(score: float) -> str:
    s = float(score)
    if s >= 78: return "A+"
    if s >= 70: return "A"
    if s >= 62: return "A-"
    if s >= 54: return "B+"
    if s >= 46: return "B"
    return "C+"


def _rung(r: dict, key: str, rank: int) -> dict:
    return {
        "rank": rank,
        "player_id": r.get("player_id"),
        "name": r.get("name"),
        "team": r.get("team"),
        "opp": r.get("opp"),
        "position": r.get("position"),
        "score": round(float(r["scores"][key]), 1),
        "grade": _grade(r["scores"][key]),
        # Carried so the site can dim a rung rather than pretend it's solid.
        "low_sample": bool(r.get("low_sample")),
        "questionable": bool(r.get("questionable")),
        "carryover": bool(r.get("carryover")),
        "thin": bool(r.get("thin")),
    }


def _select(pool: list[dict], score_of, depth: int, one_a_club: bool = False) -> list[dict]:
    """The card's selection rule, shared by the published card and the shadow
    ladder so the two can only differ by the score they rank on.

    A headline card shouldn't be padded with rows the model itself flags as
    unreliable — but in preseason there may not BE five solid ones, so
    backfill rather than publish a short ladder, and let the flag ride so the
    site can show what it is."""
    solid = [r for r in pool if not r.get("low_sample")]
    if not one_a_club:
        use = solid if len(solid) >= depth else (
            solid + [r for r in pool if r.get("low_sample")])
        return sorted(use, key=lambda r: -score_of(r))[:depth]
    # ONE RUNG A CLUB A MARKET (the one picker, bots/called_picker.py, from week 16 of 2026): a club's best man holds its rung and the next man by
    # score takes the rung a second man would have held. Same order of preference as above: solid rows first, the thin ones only when the solid
    # rows cannot fill the ladder.
    rank = lambda use: called_picker.one_a_club(sorted(use, key=lambda r: -score_of(r)))
    first = rank(solid)
    if len(first) >= depth:
        return first[:depth]
    # Short of a full ladder (few clubs on the slate): the thin rows may fill it, but ONLY for clubs that have no solid man. A thin-sample man never takes his club's
    # rung from its solid man (review 2026-12-19: the fallback used to re-rank the whole pool by score, so a low-sample man at 99 beat his club's solid man at 90).
    have = {str(r.get("team") or "") for r in first}
    thin = rank([r for r in pool if r.get("low_sample") and str(r.get("team") or "") not in have])
    return sorted(first + thin, key=lambda r: -score_of(r))[:depth]


def _playing(rows: list[dict], started_teams=None) -> list[dict]:
    """The rows that may be a rung: nobody out / IR / suspended / doubtful / on a bye, and no questionable man whose game has not started
    (bots/availability.py). `started_teams`: clubs whose game is on or done -- a questionable man there may be playing, so he is not hidden."""
    started = started_teams or set()
    return [r for r in rows if not availability.unavailable(r, started=r.get("team") in started)]


def shadow_ladder(rows: list[dict], shadow_scores: dict, depth: int = DEPTH, started_teams=None, one_a_club: bool = False) -> list[dict]:
    """Top-`depth` rungs by a SHADOW model's score (nfl_scoring.SHADOW_MODELS),
    for the prediction log only -- never the card. `shadow_scores` is
    {player_id: {"score": float, ...}} from nfl_bot.score_shadow(). Same pool
    flags and same _select() rule as build(), so a v2-vs-shadow comparison is
    the ranking and nothing else. Grading it later must use the latest log
    generated before each player's kickoff, exactly like the real card."""
    pool = [r for r in _playing(rows, started_teams)
            if isinstance((shadow_scores.get(str(r.get("player_id"))) or {}).get("score"), (int, float))]
    use = _select(pool, lambda r: float(shadow_scores[str(r["player_id"])]["score"]), depth, one_a_club)
    return [{
        "rank": i + 1,
        "player_id": r.get("player_id"),
        "name": r.get("name"),
        "team": r.get("team"),
        "opp": r.get("opp"),
        "position": r.get("position"),
        "score": round(float(shadow_scores[str(r["player_id"])]["score"]), 1),
        "low_sample": bool(r.get("low_sample")),
        "questionable": bool(r.get("questionable")),
        "carryover": bool(r.get("carryover")),
        "thin": bool(r.get("thin")),
    } for i, r in enumerate(use)]


def build(rows: list[dict], edges: dict | None = None, depth: int = DEPTH, started_teams=None, one_a_club: bool = False) -> dict:
    """{market_key: {label, bar, positions, edge, rungs:[...]}}

    `rows` are the finished payload rows — the SAME objects the Boards tab
    ranks. Building the card off the published rows rather than re-scoring is
    deliberate: the MLB side learned the hard way that two surfaces computing
    "the pick" separately will eventually name different players, and then
    nobody can tell which one is lying.

    `one_a_club` (called_picker.card_one_a_club(season, week): True from week 16 of 2026): a club holds one rung in a market. The caller passes the
    week's own answer, so an older week rebuilds exactly as it was.
    """
    edges = edges or {}
    out: dict = {}
    rows = _playing(rows, started_teams)
    for key, m in MODELS.items():
        pool = [r for r in rows
                if isinstance((r.get("scores") or {}).get(key), (int, float))]
        if not pool:
            continue

        use = _select(pool, lambda r: float(r["scores"][key]), depth, one_a_club)

        out[key] = {
            "key": key,
            "label": m["label"],
            "bar": m["bar"],
            "positions": m["pos"],
            "edge": edges.get(key),
            "rungs": [_rung(r, key, i + 1) for i, r in enumerate(use)],
        }
    return out


def summary(card: dict, public: bool | None = None) -> str:
    """Terminal view, for the workflow log.

    THE RUN LOG IS PUBLIC (2026-11-29, the site's leak review): on GitHub the log of this public repo is readable by
    anyone signed in, and it printed every rung of this week's and next week's card -- the man, his score and his
    grade -- days before the games. The card itself is sealed. So in a public run a rung prints as its slot and
    position only; a local run (no GITHUB_ACTIONS) prints the full card as before. `public` overrides for tests.
    """
    import os
    if public is None:
        public = os.environ.get("GITHUB_ACTIONS") == "true"
    lines = []
    for key, blk in card.items():
        e = blk.get("edge") or {}
        tag = (f"hit {e['hit']:.0f}% · edge {e['edge']:+.1f} ±{e['se']:.1f} ({e['trust']})"
               if e else "no measured edge")
        lines.append(f"\n{blk['label']}  —  bar {blk['bar']} · {tag}")
        for r in blk["rungs"]:
            flags = "".join([" ?" if r["questionable"] else "",
                             " ~" if r["low_sample"] else "",
                             " CO" if r["carryover"] else ""])
            if public:
                lines.append(f"  {r['rank']}. {r['position']:<3} filled{flags}  (the man is in the sealed pick card)")
                continue
            lines.append(f"  {r['rank']}. {r['score']:>5.1f} {r['grade']:<2} "
                         f"{r['name']:<24} {r['position']:<3} {r['team']} "
                         f"vs {r['opp'] or '?'}{flags}")
    return "\n".join(lines)
