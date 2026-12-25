#!/usr/bin/env python3
"""weather_nws.py -- the one weather reader, football and baseball (2026-12-25).

SOURCE. The National Weather Service API (api.weather.gov): public data, free for any use, no key. Two small requests a
stadium (the point, then its hourly grid), once a run. It covers the United States only.

THE SNAPSHOT, the same keys in both sports, every key always there (None = not known):
  taken_at      when the forecast was read, UTC          source       "nws", or None when there is no forecast
  temp_f        temperature                              feels_like_f, humidity_pct
  wind_mph      steady wind                              wind_deg     the compass direction it blows FROM (0 = north)
  gust_mph      gusts, when given                        rain_chance  percent, the highest over the hours, when given
  rain_mm       rain over the hours                      snow_cm      snow over the hours
  hours         how many hours from the start it covers  indoors      dome or closed roof
  roof          how the roof was taken                   none         why there is no forecast, or None

THE RULES
  * Read only BEFORE the start. From the start on, the last stored snapshot stands; if there was none there is none.
  * A stored snapshot younger than FRESH_FOR is used again, so a rebuild inside the hour asks nothing.
  * MISSING IS MISSING: no number is ever filled in. No forecast = no adjustment, and the board still ships.
  * Outside the United States there is no forecast and the snapshot says so.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from typing import Any, Callable

import requests

SOURCE = "nws"
POINTS = "https://api.weather.gov/points/{lat:.4f},{lon:.4f}"
HEADERS = {"User-Agent": "game-forecast-reader/1.0", "Accept": "application/geo+json"}   # a generic name: the API only asks for one
TIMEOUT = 10
HORIZON = dt.timedelta(days=6.5)       # the grid runs about a week out
FRESH_FOR = dt.timedelta(minutes=60)
GIVE_UP_AFTER = 3                      # failures in a row before the run stops asking
OUTSIDE = "no forecast: outside the service's area"
NOT_STORED = "no forecast was stored before the start"
NUMBERS = ("temp_f", "feels_like_f", "humidity_pct", "wind_mph", "wind_deg", "gust_mph", "rain_chance", "rain_mm", "snow_cm")
KEYS = ("taken_at", "source", *NUMBERS, "hours", "indoors", "roof", "none")


def instant(v: Any) -> dt.datetime | None:
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.replace(tzinfo=dt.timezone.utc) if t.tzinfo is None else t.astimezone(dt.timezone.utc)


def in_us(country: Any) -> bool:
    """True unless a country is named and it is not the United States."""
    return not country or str(country).strip().upper() in ("USA", "US", "UNITED STATES")


def empty(indoors: bool, roof: str, none: str) -> dict:
    """A snapshot with no forecast, saying why."""
    return {**dict.fromkeys(KEYS), "indoors": bool(indoors), "roof": roof, "none": none}


# ── reading the grid ─────────────────────────────────────────────────────────
_DUR = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?)?$")


def _spans(layer: dict | None):
    """(start, hours, value) for each run of hours in one grid layer."""
    for v in (layer or {}).get("values") or []:
        start, _, dur = str(v.get("validTime") or "").partition("/")
        t, m = instant(start), _DUR.match(dur)
        if t is None or not m or v.get("value") is None:
            continue
        hours = int(m.group(1) or 0) * 24 + int(m.group(2) or 0)
        if hours:
            yield t, hours, float(v["value"])


def _hourly(layer, t0, hours) -> list[float] | None:
    """The value at each hour; None unless every hour is there."""
    got = []
    for i in range(hours):
        h = t0 + dt.timedelta(hours=i)
        got += [v for t, n, v in _spans(layer) if t <= h < t + dt.timedelta(hours=n)][:1]
    return got if len(got) == hours else None


def _mean(vals) -> float | None:
    return sum(vals) / len(vals) if vals else None


def _heading(vals) -> float | None:
    """The average of compass directions (350 and 10 average to 0, not 180)."""
    if not vals:
        return None
    x, y = sum(math.cos(math.radians(v)) for v in vals), sum(math.sin(math.radians(v)) for v in vals)
    return math.degrees(math.atan2(y, x)) % 360 if math.hypot(x, y) > 1e-6 else None


def _total(layer, t0, hours) -> float | None:
    """A total (rain, snow) over the hours, each run of hours shared out evenly."""
    t1, tot, seen = t0 + dt.timedelta(hours=hours), 0.0, 0.0
    for t, n, v in _spans(layer):
        over = (min(t1, t + dt.timedelta(hours=n)) - max(t0, t)).total_seconds() / 3600
        if over > 0:
            tot += v * over / n
            seen += over
    return tot if seen >= hours else None


def parse_grid(props: dict, start: dt.datetime, hours: int) -> dict | None:
    """The numbers off one grid answer (metric in, US units out). None without a wind number."""
    t0 = start.replace(minute=0, second=0, microsecond=0)
    at = lambda k: _hourly(props.get(k), t0, hours)
    wind = _mean(at("windSpeed"))
    if wind is None:
        return None
    r = lambda v, k=1.0, add=0.0, dp=1: None if v is None else round(v * k + add, dp)
    pop, deg = at("probabilityOfPrecipitation"), r(_heading(at("windDirection")), dp=0)
    return {"temp_f": r(_mean(at("temperature")), 1.8, 32.0), "feels_like_f": r(_mean(at("apparentTemperature")), 1.8, 32.0),
            "humidity_pct": r(_mean(at("relativeHumidity")), dp=0), "wind_mph": r(wind, 0.621371),
            "wind_deg": None if deg is None else deg % 360, "gust_mph": r(_mean(at("windGust")), 0.621371),
            "rain_chance": max(pop) if pop else None, "rain_mm": r(_total(props.get("quantitativePrecipitation"), t0, hours), dp=2),
            "snow_cm": r(_total(props.get("snowfallAmount"), t0, hours), 0.1, dp=2)}


def _get_json(url: str) -> dict:
    r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


class Reader:
    """One run's reads: each stadium is asked once, and a dead service is asked GIVE_UP_AFTER times and then left alone."""

    def __init__(self, get: Callable[[str], dict] | None = None):
        self.get, self.grids, self.outside, self.misses, self.requests = get or _get_json, {}, set(), 0, 0

    def grid(self, lat: float, lon: float) -> dict | None:
        key = (round(lat, 4), round(lon, 4))
        if key not in self.grids:
            self.grids[key] = None
            if self.misses < GIVE_UP_AFTER:
                asking = "point"
                try:
                    self.requests += 1
                    url = self.get(POINTS.format(lat=lat, lon=lon))["properties"]["forecastGridData"]
                    asking = "grid"
                    self.requests += 1
                    self.grids[key] = self.get(url)["properties"]
                    self.misses = 0
                except Exception as exc:  # noqa: BLE001 -- the forecast never costs the board
                    if asking == "point" and getattr(getattr(exc, "response", None), "status_code", None) == 404:
                        self.outside.add(key)          # the service answered: it does not cover this place
                    else:
                        self.misses += 1
                        print(f"  forecast: no answer for a stadium ({type(exc).__name__})")
        return self.grids[key]


def snapshot(lat: float | None, lon: float | None, start: Any, *, indoors: bool, roof: str, hours: int, country: Any = None,
             nowhere: str = "no stadium location", prior: dict | None = None, now: dt.datetime | None = None,
             reader: Reader | None = None) -> dict:
    """The snapshot for one game. `prior` is the one stored by an earlier build of the same game, if any."""
    now, t = now or dt.datetime.now(dt.timezone.utc), instant(start)
    if t is None or now >= t:
        return prior or empty(indoors, roof, NOT_STORED)
    if indoors:
        return empty(True, roof, "indoors")
    if not in_us(country):
        return empty(False, roof, OUTSIDE)
    if lat is None or lon is None:
        return empty(False, roof, nowhere)
    taken = instant((prior or {}).get("taken_at"))
    usable = bool(prior and taken and prior.get("wind_mph") is not None and not prior.get("indoors"))
    if usable and now - taken < FRESH_FOR:
        return {**prior, "roof": roof}
    if t - now > HORIZON:
        return empty(False, roof, "too far out")
    reader = reader or Reader()
    got = None
    try:
        props = reader.grid(lat, lon)
        got = parse_grid(props, t, hours) if props else None
    except Exception as exc:  # noqa: BLE001
        print(f"  forecast: could not be read ({type(exc).__name__})")
    if got:
        return {**empty(False, roof, ""), **got, "taken_at": now.isoformat(timespec="seconds"), "source": SOURCE, "hours": hours, "none": None}
    if usable:
        return {**prior, "roof": roof}         # the last good read before the start, with its own time
    return empty(False, roof, OUTSIDE if (round(lat, 4), round(lon, 4)) in reader.outside else "no forecast")
