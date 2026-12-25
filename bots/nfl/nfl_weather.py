#!/usr/bin/env python3
"""nfl_weather.py -- the forecast for each open-air game, read before kickoff and kept with the board (2026-12-25).

WHY. The schedule file's `wind` is written AFTER a game, so the kicking score's weather term read 0 mph for every game it
ever priced, and a retractable roof nobody had announced yet read as outdoors. This module reads a forecast instead.

SOURCE. The National Weather Service API (api.weather.gov): public data, free for any use, no key. Two small requests a
stadium (the point, then its hourly grid), once a run. It covers the United States only: a game abroad has no forecast.

THE RULES
  * A forecast is read only BEFORE kickoff. From kickoff on, the one stored with the last pregame board is carried forward
    unchanged; if none was stored there is none. Nothing about the weather is learned after a game starts.
  * MISSING IS MISSING. No forecast = no adjustment: the kicking term takes a typical open-air wind (TYPICAL_WIND_MPH), which
    neither helps nor hurts him against other open-air kickers, and the lane term is zero. It is never read as a calm day.
  * ROOFS. A dome is indoors. A retractable roof goes by its announced state in the schedule. Not announced = CLOSED: the five
    buildings played 279 of 325 games closed from 2019 to 2026 (nflverse schedules), none of them under three in four.
  * Every failure is soft: the board ships without the number and the log says so.

STORED. Each game row in the week file carries `forecast` (what was read, when, and how the roof was taken); the run's
prediction log header carries the same rows, so a replay can use what was known at that run.
"""
from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path
from typing import Any, Callable

import polars as pl
import requests

SOURCE = "nws"
POINTS = "https://api.weather.gov/points/{lat:.4f},{lon:.4f}"
HEADERS = {"User-Agent": "nfl-forecast-reader/1.0", "Accept": "application/geo+json"}   # a generic name: the API only asks for one
TIMEOUT = 10
GAME_HOURS = 4                      # kickoff hour and the three after it
HORIZON = dt.timedelta(days=6.5)    # the grid runs about a week out
FRESH_FOR = dt.timedelta(minutes=45)   # a stored read younger than this is used again instead of asking twice
GIVE_UP_AFTER = 3                   # failures in a row before the run stops asking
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


def _instant(v: Any) -> dt.datetime | None:
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.replace(tzinfo=dt.timezone.utc) if t.tzinfo is None else t.astimezone(dt.timezone.utc)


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


# ── reading the grid ─────────────────────────────────────────────────────────
_DUR = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?)?$")


def _spans(layer: dict | None):
    """(start, hours, value) for each run of hours in one grid layer."""
    for v in (layer or {}).get("values") or []:
        start, _, dur = str(v.get("validTime") or "").partition("/")
        t, m = _instant(start), _DUR.match(dur)
        if t is None or not m or v.get("value") is None:
            continue
        hours = int(m.group(1) or 0) * 24 + int(m.group(2) or 0)
        if hours:
            yield t, hours, float(v["value"])


def _mean(layer, t0) -> float | None:
    """Average over the game's hours; None unless every hour is there."""
    got = []
    for i in range(GAME_HOURS):
        h = t0 + dt.timedelta(hours=i)
        got += [v for t, n, v in _spans(layer) if t <= h < t + dt.timedelta(hours=n)][:1]
    return sum(got) / len(got) if len(got) == GAME_HOURS else None


def _total(layer, t0) -> float | None:
    """A total (rain, snow) over the game's hours, each run of hours shared out evenly."""
    t1, tot, seen = t0 + dt.timedelta(hours=GAME_HOURS), 0.0, 0.0
    for t, n, v in _spans(layer):
        over = (min(t1, t + dt.timedelta(hours=n)) - max(t0, t)).total_seconds() / 3600
        if over > 0:
            tot += v * over / n
            seen += over
    return tot if seen >= GAME_HOURS else None


def parse_grid(props: dict, kickoff: dt.datetime) -> dict | None:
    """The game's numbers off one grid answer (metric in, US units out). None without a wind number."""
    t0 = kickoff.replace(minute=0, second=0, microsecond=0)
    wind = _mean(props.get("windSpeed"), t0)
    if wind is None:
        return None
    temp, gust = _mean(props.get("temperature"), t0), _mean(props.get("windGust"), t0)
    rain, snow = _total(props.get("quantitativePrecipitation"), t0), _total(props.get("snowfallAmount"), t0)
    r = lambda v, k=1.0, add=0.0, dp=1: None if v is None else round(v * k + add, dp)
    return {"wind_mph": r(wind, 0.621371), "gust_mph": r(gust, 0.621371), "temp_f": r(temp, 1.8, 32.0),
            "precip_mm": r(rain, dp=2), "snow_cm": r(snow, 0.1, dp=2)}


def _get_json(url: str) -> dict:
    r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


class Reader:
    """One run's reads: each stadium is asked once, and a dead service is asked GIVE_UP_AFTER times and then left alone."""

    def __init__(self, get: Callable[[str], dict] = _get_json):
        self.get, self.grids, self.misses, self.requests = get, {}, 0, 0

    def grid(self, lat: float, lon: float) -> dict | None:
        key = (lat, lon)
        if key not in self.grids:
            self.grids[key] = None
            if self.misses < GIVE_UP_AFTER:
                try:
                    self.requests += 1
                    url = self.get(POINTS.format(lat=lat, lon=lon))["properties"]["forecastGridData"]
                    self.requests += 1
                    self.grids[key] = self.get(url)["properties"]
                    self.misses = 0
                except Exception as exc:  # noqa: BLE001 -- the forecast never costs the board
                    self.misses += 1
                    print(f"  forecast: no answer for a stadium ({type(exc).__name__})")
        return self.grids[key]


def attach(games: list[dict], prior: dict[str, dict] | None = None, roofs: dict[str, str] | None = None,
           now: dt.datetime | None = None, reader: Reader | None = None) -> list[dict]:
    """New game rows, each with `forecast`. `prior` is {game_id: forecast} off the last published board; `roofs` is
    {home club: the schedule's roof word}. A started game is never read again."""
    now = now or dt.datetime.now(dt.timezone.utc)
    prior, roofs, reader = prior or {}, roofs or {}, reader or Reader()
    out = []
    for g in games:
        ko, old = _instant(g.get("kickoff")), prior.get(str(g.get("game_id")))
        if ko is None or now >= ko or g.get("state") in ("in", "post"):
            if not old:
                indoors, how = roof_of(g)          # the building only: no roof news and no weather from after the start
                old = {"source": None, "indoors": indoors, "roof": how, "note": "no forecast was stored before kickoff"}
            out.append({**g, "forecast": old})
            continue
        indoors, how = roof_of(g, roofs.get(g.get("home")))
        fc = {"source": None, "indoors": indoors, "roof": how}
        if not indoors:
            read_at = _instant((old or {}).get("read_at"))
            usable = bool(old and old.get("wind_mph") is not None and not old.get("indoors") and read_at)
            if usable and now - read_at < FRESH_FOR:
                fc = {**old, "roof": how}
            elif g.get("neutral_site") or g.get("home") not in VENUES:
                fc["note"] = "not a home stadium we hold"
            elif ko - now > HORIZON:
                fc["note"] = "too far out"
            else:
                lat, lon, _ = VENUES[g["home"]]
                props = reader.grid(lat, lon)
                got = None
                try:
                    got = parse_grid(props, ko) if props else None
                except Exception as exc:  # noqa: BLE001
                    print(f"  forecast: could not be read ({type(exc).__name__})")
                if got:
                    fc = {**fc, **got, "source": SOURCE, "read_at": now.isoformat(timespec="seconds")}
                elif usable:
                    fc = {**old, "roof": how}      # the last good pregame read, with its own read_at
                else:
                    fc["note"] = "no forecast"
        out.append({**g, "forecast": fc})
    n_open = sum(1 for g in out if not (g["forecast"] or {}).get("indoors"))
    n_got = sum(1 for g in out if (g["forecast"] or {}).get("wind_mph") is not None)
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
    wx = pl.DataFrame(rows, schema={"team": pl.Utf8, "_wind": pl.Float64, "_ind": pl.Int8, "_fc": pl.Float64}) \
        .unique(subset=["team"], keep="first")
    drop = [c for c in ("wind_mph", "indoors", "fc_wind") if c in tbl.columns]
    return (tbl.drop(drop).join(wx, on="team", how="left", maintain_order="left")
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
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # bots/sealed_data.py
            import sealed_data
            from nfl_odds_fetch import DATA_RAW
            body = json.loads(sealed_data.urlopen_read(f"{DATA_RAW}/{name}", timeout=20))
        if body.get("season") != season or body.get("week") != week:
            return {}
        return {str(g["game_id"]): g["forecast"] for g in body.get("games") or [] if g.get("game_id") and g.get("forecast")}
    except Exception as exc:  # noqa: BLE001
        print(f"  forecast: the last board could not be read ({type(exc).__name__}); started games go without")
        return {}
