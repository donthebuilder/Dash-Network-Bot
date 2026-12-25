#!/usr/bin/env python3
"""nfl_weather.py -- the forecast for each open-air football game, read before kickoff and kept with the board (2026-12-25).

WHY. The schedule file's `wind` is written AFTER a game, so the kicking score's weather term read 0 mph for every game it
ever priced, and a retractable roof nobody had announced yet read as outdoors. The reader, its rules and the snapshot's shape
are bots/weather_nws.py, shared with baseball. This file knows the stadiums, the roofs and where the numbers go.

ROOFS. A dome is indoors. A retractable roof goes by its announced state in the schedule. Not announced = CLOSED: the five
buildings played 279 of 325 games closed from 2019 to 2026 (nflverse schedules), none of them under three in four.
NO FORECAST = NO ADJUSTMENT: the kicking term takes a typical open-air wind (TYPICAL_WIND_MPH), which neither helps nor hurts
a man against other open-air kickers, and the lane term is zero. It is never read as a calm day.

STORED. Each game row in the week file carries `forecast`, the snapshot; the run's prediction log header carries the same
rows as `game_forecasts`, so a replay can use what was known at that run.
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import polars as pl

sys.path.append(str(Path(__file__).resolve().parent.parent))   # bots/weather_nws.py, bots/sealed_data.py
import weather_nws as wx  # noqa: E402

GAME_HOURS = 4                      # kickoff hour and the three after it
TYPICAL_WIND_MPH = 8.5              # median day-before forecast (National Blend of Models), open-air games 2023-26

# Home field -> (latitude, longitude, roof). Coordinates are the stadiums' own.
VENUES: dict[str, tuple[float, float, str]] = {
    "ARI": (33.53, -112.26, "retractable"), "ATL": (33.76, -84.40, "retractable"), "BAL": (39.28, -76.62, "open"),
    "BUF": (42.77, -78.79, "open"), "CAR": (35.23, -80.85, "open"), "CHI": (41.86, -87.62, "open"),
    "CIN": (39.10, -84.52, "open"), "CLE": (41.51, -81.70, "open"), "DAL": (32.75, -97.09, "retractable"),
    "DEN": (39.74, -105.02, "open"), "DET": (42.34, -83.05, "dome"), "GB": (44.50, -88.06, "open"),
    "HOU": (29.68, -95.41, "retractable"), "IND": (39.76, -86.16, "retractable"), "JAX": (30.32, -81.64, "open"),
    "KC": (39.05, -94.48, "open"), "LA": (33.95, -118.34, "dome"), "LAC": (33.95, -118.34, "dome"),
    "LV": (36.09, -115.18, "dome"), "MIA": (25.96, -80.24, "open"), "MIN": (44.97, -93.26, "dome"),
    "NE": (42.09, -71.26, "open"), "NO": (29.95, -90.08, "dome"), "NYG": (40.81, -74.07, "open"),
    "NYJ": (40.81, -74.07, "open"), "PHI": (39.90, -75.17, "open"), "PIT": (40.45, -80.02, "open"),
    "SF": (37.40, -121.97, "open"), "SEA": (47.60, -122.33, "open"), "TB": (27.98, -82.50, "open"),
    "TEN": (36.17, -86.77, "open"), "WAS": (38.91, -76.86, "open"),
}


def roof_of(game: dict, announced: str | None = None) -> tuple[bool, str]:
    """(indoors, how we know). `announced` is the schedule's roof word for this game, when it has one."""
    if game.get("neutral_site"):
        return bool(game.get("indoors")), "neutral site"
    word = str(announced or "").strip().lower()
    if word in ("dome", "closed"):
        return True, word
    if word in ("open", "outdoors"):
        return False, word
    kind = VENUES.get(game.get("home") or "", (0, 0, "open"))[2]
    if kind == "dome":
        return True, "dome"
    if kind == "retractable":
        return True, "retractable, not announced: taken as closed"
    return False, "outdoors"


def attach(games: list[dict], prior: dict[str, dict] | None = None, roofs: dict[str, str] | None = None,
           now: dt.datetime | None = None, reader: wx.Reader | None = None) -> list[dict]:
    """New game rows, each with `forecast`. `prior` is {game_id: snapshot} off the last published board; `roofs` is
    {home club: the schedule's roof word}. A started game is never read again."""
    now, prior, roofs, reader = now or dt.datetime.now(dt.timezone.utc), prior or {}, roofs or {}, reader or wx.Reader()
    out = []
    for g in games:
        # under way before its listed kickoff counts as started; nothing about the roof is learned after the start either
        under_way = g.get("state") in ("in", "post")
        start = None if under_way else g.get("kickoff")
        t = wx.instant(start)
        started = t is None or now >= t
        indoors, how = roof_of(g, None if started else roofs.get(g.get("home")))
        lat, lon, _ = (None, None, None) if g.get("neutral_site") else VENUES.get(g.get("home") or "", (None, None, None))
        out.append({**g, "forecast": wx.snapshot(lat, lon, start, indoors=indoors, roof=how, hours=GAME_HOURS,
                                                 country=g.get("venue_country"), nowhere="not a home stadium we hold",
                                                 prior=prior.get(str(g.get("game_id"))), now=now, reader=reader)})
    n_open = sum(1 for g in out if not g["forecast"]["indoors"])
    n_got = sum(1 for g in out if g["forecast"]["wind_mph"] is not None)
    print(f"  forecast: {n_got} of {n_open} open-air games have one ({reader.requests} requests)")
    return out


def apply(tbl: pl.DataFrame, games: list[dict]) -> pl.DataFrame:
    """Put the stored forecast on the feature rows: `wind_mph` and `indoors` (the kicking term) and `fc_wind` (the lane
    term, nfl_scoring.wind_points). Reads only `forecast` off the game rows, so what scored is what was stored."""
    if tbl.is_empty() or "team" not in tbl.columns:
        return tbl
    rows = []
    for g in games:
        fc = g.get("forecast") or {}
        ind, wind = bool(fc.get("indoors")), fc.get("wind_mph")
        for side in ("home", "away"):
            rows.append({"team": g.get(side), "_wind": 0.0 if ind else float(TYPICAL_WIND_MPH if wind is None else wind),
                         "_ind": int(ind), "_fc": None if ind or wind is None else float(wind)})
    if not rows:
        return tbl
    by_team = pl.DataFrame(rows, schema={"team": pl.Utf8, "_wind": pl.Float64, "_ind": pl.Int8, "_fc": pl.Float64}) \
        .unique(subset=["team"], keep="first")
    drop = [c for c in ("wind_mph", "indoors", "fc_wind") if c in tbl.columns]
    return (tbl.drop(drop).join(by_team, on="team", how="left", maintain_order="left")
               .with_columns(pl.col("_wind").fill_null(TYPICAL_WIND_MPH).alias("wind_mph"),
                             pl.col("_ind").fill_null(0).alias("indoors"), pl.col("_fc").alias("fc_wind"))
               .drop("_wind", "_ind", "_fc"))


def announced_roofs(tbl: pl.DataFrame) -> dict[str, str]:
    """{home club: the schedule's roof word} off the feature rows; a roof not announced yet is simply absent."""
    if not {"team", "roof", "is_home"} <= set(tbl.columns):
        return {}
    d = tbl.filter((pl.col("is_home") == 1) & pl.col("roof").is_not_null()).select("team", "roof").unique()
    return dict(d.iter_rows())


def prior_forecasts(out_dir: Path, prefix: str, season: int, week: int | None) -> dict[str, dict]:
    """{game_id: forecast} off the last published board for this very week: the file on disk, else the data branch."""
    import json
    name = f"{prefix}week.json"
    try:
        p = Path(out_dir) / name
        if p.exists():
            body = json.loads(p.read_text())
        else:
            import sealed_data
            from nfl_odds_fetch import DATA_RAW
            body = json.loads(sealed_data.urlopen_read(f"{DATA_RAW}/{name}", timeout=20))
        if body.get("season") != season or body.get("week") != week:
            return {}
        return {str(g["game_id"]): g["forecast"] for g in body.get("games") or [] if g.get("game_id") and g.get("forecast")}
    except Exception as exc:  # noqa: BLE001
        print(f"  forecast: the last board could not be read ({type(exc).__name__}); started games go without")
        return {}
