# MODELS.md — model version changelog

**This file is the living record of what scoring logic produced which
predictions.** It exists because before 2026-08-21 no prediction row carried
any record of which version of the scoring logic produced it — a weight
change left no mark on the output, so the archive could silently mix two
different models under one label with no way to separate them later (see
`docs/DASH_MODEL_INVENTORY.md` and the 2026-07-14 HR model swap, which is
exactly this problem: known to have happened, un-recoverable at the row
level because nothing stamped it).

Source of truth for the current version strings: `bots/model_registry.py`
(`MODEL_FAMILY`, `MODEL_VERSIONS`, `SCHEMA_VERSION`). This document is the
*narrative* — why each version is what it is, and when it should change.
The registry module is the thing the bot actually imports.

---

## Current model versions (as of 2026-12-25)

| Market | Version | What it represents |
|---|---|---|
| `hr` | `mlb_hr_v7` | The home-run score (`hr_score`) — the blend in `MODEL_WEIGHTS["hr_blend"]` plus the HR gate, caps, and recency multiplier. The flagship score; every other market's version below is versioned independently of it. |
| `hr_shadow` | `mlb_hr_v1_recency` | The recency-first HR variant kept alongside the production HR score for comparison (`hr_score_shadow`) — an older blend, not a candidate replacement. |
| `hit` | `mlb_hit_v2` | The 1+ hit score (`hit_score`). |
| `hrr` | `mlb_hrr_v2` | The hits+runs+RBI production score (`hrr_score`). |
| `contact` | `mlb_contact_v2` | The contact/total-bases score (`contact_score`). |
| `overall` | `mlb_overall_v3` | The blended top-pick score (`overall_score`) — HR + HRR + HIT. |
| `top_board` | `mlb_top_v3` | The Top Board ranking score (`top_board_score_v2`). |
| `hrw` | `mlb_hrw_v1` | Home Run Window — today's HR-timing score (`hrw_score`). |
| `multi_hit` | `mlb_multihit_v1` | The multi-hit score (`multi_hit_score`). |
| `picks` | `mlb_pickmap_v4` | The designation/selection logic (`build_game_pick_role_map()`; a second map, `build_team_lane_role_map()`, labelled `mlb_pickmap_v5_tiers`, is built and OFF behind `MLB_TIER_PICKS=on`) that decides who gets called TOP / HR / HIT / HRR / CONTACT on a given slate. This is versioned too, separately from any score, because it is itself a model: it determines who gets evaluated as "the pick," and changing the selection logic (e.g. the 2026-08 double-up redesign) can move results without any score formula changing at all. |

`SCHEMA_VERSION = 3` — the *shape* of a published/archived prediction
record (field names and types). See "Model version vs schema version"
below.

---

## What each version number means

A version string is `{market}_v{N}` (the shadow model additionally carries
a trailing qualifier, `mlb_hr_v1_recency`, because it is a genuinely
different model rather than a newer generation of the same one). `N` is a
plain monotonic integer per market — never reused, never rewritten in
place, no semantic-versioning tiers (no patch/minor/major). Semver exists
to promise API compatibility to downstream consumers; nothing here consumes
a Moonshot model version as an API contract. The only consumer is an
evaluation join, and for that consumer the question is binary.

## When a model version should change

**The rule: bump the integer if and only if the change could alter the
numeric output for at least one historical input.** If it can, it is a
different version — even if the change moves a score by 0.1 points. There
is no smaller category than "different version"; a "patch" that nudges
scores still makes the old and new rows non-exchangeable, and pooling them
under one label is a silent error.

Bumps **(the change can move a number):**

- Any edit to `MODEL_WEIGHTS` (blend weights, gate thresholds, caps,
  recency multiplier).
- Adding, removing, or redefining a blend term or input transform.
- Swapping the underlying model (the 2026-07-14 HR model swap is the
  canonical example of a change that should have bumped a version and
  didn't, because no registry existed yet).
- A bug fix that changes a produced number. A fix is not exempt — history
  written under the buggy logic is still a different population from
  history written after the fix, whether or not the fix was "correct."
- A change to `build_game_pick_role_map()` / the designation logic bumps
  `picks`, not any individual score's version.

Not bumps **(the change cannot move a number):**

- A refactor, rename, or extracted function whose output is bit-identical.
- A comment, a log message, a Discord/report wording change.
- Any frontend/display change (`components/**`, `lib/**`, Streamlit
  layout). The site is not a model.
- A crash fix, retry-logic change, or cache-plumbing edit with identical
  scoring output.
- A dependency upgrade (e.g. `pybaseball`) that happens to move scores with
  no code change on this side. That is real and worth knowing about, but it
  is *input drift*, not a model-version event — it belongs in a run's
  environment metadata (`run_meta.env`), not in `MODEL_VERSIONS`. Folding
  data-source drift into the model version would mean bumping constantly
  for changes nobody made; ignoring it entirely would mean an unexplained
  discontinuity in the archive with no record of why. Recording it in
  `env` is the answer that does neither.

## Model version vs. schema version — why they're separate

`MODEL_VERSIONS` answers "what logic produced this number?" `SCHEMA_VERSION`
answers "can my parser read this row's shape?" They change on different
clocks — a field getting added to the prediction log doesn't mean the HR
model changed, and an HR weight edit doesn't mean the record's field names
moved — and conflating them means every row-shape change would falsely look
like a scoring change (or vice versa) to anything doing version-based
analysis. `SCHEMA_VERSION` bumps when: a field is added, renamed, or
removed from the prediction-log or run-meta record shape. It does not bump
for a weight change, and `MODEL_VERSIONS` does not bump for an added field.

## How current versions relate to history

The version strings in `bots/model_registry.py` are **labels for today's
logic**, declared the day the registry was created (2026-08-21). They are
not a claim about when each market's scoring last actually changed, and
**no historical file is rewritten to carry them.** Two consequences:

1. Rows written before this registry existed carry no `model_version` at
   all — `HitterRecord.model_version` defaults to `""` on any row that
   predates this change, and stays that way forever. At analysis time,
   treat unstamped history as `pre_registry`: known to exist, not
   attributable to `mlb_hr_v3` or any other specific version, because it
   wasn't produced under a regime that recorded one.
2. The 2026-07-14 HR model swap (see `docs/DASH_MODEL_INVENTORY.md`) is a
   real, dated logic change that happened before this registry existed. It
   is not un-happened by `mlb_hr_v3` being "the current version" — it means
   the archive genuinely contains at least two HR-model generations, none
   of them stamped, and nothing in this file should be read as claiming
   otherwise.

## config_hash — the machine-verifiable backstop (2026-08-21)

Everything above this section describes `model_version`: a **declared**
label, written by a human, that depends on that human remembering to bump
it. `bots/model_registry.py`'s own docstring says the honest thing about
that: *"It does not hash config to auto-detect an unbumped drift. Versions
here are declared, not derived."* That is real progress over no trail at
all, but it means a weight (or gate, or threshold) edit that lands without
a version bump is invisible — every row before and after still reads
`model_version: "mlb_hr_v3"`, with nothing to tell them apart.

`config_hash` (`bots/config_fingerprint.py`) is the backstop: a
**derived**, deterministic fingerprint of the exact scoring configuration
in effect when a row was scored, computed the same way every time with no
human step to forget. Three fields now travel together, and they answer
three different questions:

| Field | Answers | Source |
|---|---|---|
| `model_version` | What logic did we **intend** to run? | Declared by a human in `model_registry.py` |
| `git_sha` | What source **commit** executed? | `git rev-parse HEAD` at run time |
| `config_hash` | What scoring configuration was **actually in effect**? | Derived, deterministically, from the configuration itself |

None of the three replaces either of the others. `git_sha` can be identical
across two runs that scored differently if a *config* value came from
somewhere other than the committed source (it doesn't, today, but the
distinction is the point: `git_sha` answers "which commit," not "which
config"). `model_version` can be identical across two runs that scored
differently if a human forgot to bump it — that is exactly the case
`config_hash` exists to catch.

### What determines the HR Score today (the inspection this feature is built on)

Before building this, the working assumption was that `MODEL_WEIGHTS` was
the HR scoring surface. It is not — it's the *centralized, deliberately
extracted* surface, and `MODEL_WEIGHTS`'s own header comment already says
so ("the hit/HRR/contact sub-formulas still have their weights inline for
now"). Tracing `apply_model_v2_layers()` (the ~1,300-line function that
actually computes `hr_score`) end to end found dozens of literal
thresholds and multipliers that are just as capable of moving the score and
live in no dict at all: the trap multipliers (0.72/0.78/0.70/0.80/0.82/
0.86/0.84), the HR-gate penalty/bonus ladder (-18/-8/-6/+3/+5/+8), the
hard-cap trap (45.0), the `strong_confirmed` signal thresholds — and, found
in the course of this work, the single most recently-tuned number in the
whole pipeline: the 2026-07-31 shadow re-anchor, `_hr_form_anchor = 0.30`,
blended against a hard-coded `0.80 * hr_score + 0.20 * season_power`,
neither of which is in `MODEL_WEIGHTS`. A fingerprint over `MODEL_WEIGHTS`
alone would have missed exactly the kind of change this feature exists to
catch.

### Design: two layers, one hash

`config_hash` combines, into one canonical dict before hashing:

1. **`weights`** — the real `MODEL_WEIGHTS["hr_blend"]` /
   `["hr_gate_thresholds"]` / `["recency_multiplier"]`, as literal data.
2. **`formula_structure_sha256`** — a hash of the **AST structure** (not
   the source text) of the functions that turn those weights + the raw
   per-player signals into `hr_score`: `apply_model_v2_layers`,
   `minmax_norm`, `_hr2_clip`, `_spot_damage_for_batter`. Whitespace,
   indentation, and every `#` comment are never part of the AST at all,
   and each function's own leading docstring is stripped before hashing —
   this codebase's dominant style of change is exactly that kind of
   comment/rationale edit (see the giant audit-log comment blocks
   throughout `mlb_dashboard.py`), and those are not scoring changes.
   Everything else — a literal number, an operator, a comparison, a
   branch, a call — changes the hash.

Then: canonical JSON (sorted keys, compact separators, stable float
`repr()`) → UTF-8 → SHA-256 → `"sha256:<64 hex>"`. Full digest always kept;
a caller that wants a short display form slices the string.

**Deliberately conservative in one direction.** A pure rename/refactor with
bit-identical output can still flip the formula-structure hash (AST
structure includes local identifier names, though not the function's own
top-level name — that's supplied externally and stripped from the dumped
structure to avoid double-counting). That is the safe side of the
tradeoff: an occasional false "config changed" flag on a refactor is a
two-minute check; a missed real constant change is a wrong model-evaluation
decision.

**Known, documented scope limit.** `apply_model_v2_layers()` computes HR
alongside sibling markets (hit/hrr/contact soft-multiplier adjustments,
`best_blend_score`, `top_board_raw`, `alt_hr_score`, `longest_hr_score`) in
one pass — structurally interleaved in the current code, not split apart by
this change (that would be a scoring-code refactor, out of scope for a
provenance-only change). Consequence: `hr_config_hash()` can also change
when a *sibling* market's formula changes, even though `hr_score` itself
did not move. That is over-inclusion, not under-inclusion — an extra false
flag to check by eye, never a missed real HR change.

Only the `hr` market has a `config_hash` today. Extending the same pattern
to `hit`/`hrr`/`contact`/etc. is straightforward repetition once someone
wants it costed against those markets' own inline-constant surfaces — not
done here (Task 6+ scope note, not a design limit).

### Never hashed

Timestamps, `run_id`, `git_sha`, environment/package versions, player data,
outcome data — anything that varies per-run or per-input rather than
per-configuration. `config_hash` answers "what configuration," never
"which run" or "which data."

### The rule, restated with a backstop now in place

**Any scoring configuration change should normally receive both a new
semantic model version and a new config hash.** The hash is the backstop
that detects when the version bump was forgotten — not a replacement for
bumping it. A `model_version`'s included rows carrying more than one
distinct `config_hash` is exactly that failure caught in the act; see
`bots/eval_report.py`'s CONFIG PROVENANCE section, which reports it as a
loud warning rather than pooling the rows silently, and never suppresses
that warning just because `--model-version` narrowed the report down to
the contaminated version.

### How it flows through the pipeline

`run_meta["config_hashes"] = {"hr": "sha256:..."}` (alongside
`model_versions`, `git_sha`) → copied onto `HitterRecord.config_hash` for
every freshly-scored row, same defaulted-field safety as `model_version`/
`run_id` (`""` means "written before this field existed, or hashing failed
this run" — never backfilled) → copied onto each prediction-log row (a
hash/reference, not the config blob itself) → preserved on
`prediction_of_record` the instant a game_pk locks, alongside `run_id`/
`model_version`/`generated_at`, immutable from that instant exactly like
they are → read by `eval_report.py`, which reports drift instead of hiding
it and supports `--config-hash` as an explicit filter alongside
`--model-version`.

Legacy `prediction_of_record` entries locked before `config_hash` existed
carry `config_hash: null` forever — never backfilled with today's live
hash, exactly the same historical-honesty rule `generated_at`/
`model_version` already follow (see "How current versions relate to
history" above).

## How to document a future version bump

When a change lands that bumps a version per the rule above, append a new
dated block to this section (never edit a previous block — this file is
append-only for the same reason the prediction log is):

```
## mlb_hr_v4 — 2026-09-14
supersedes: mlb_hr_v3
commit: <git sha>
what changed: <one paragraph — which weight/term/threshold, and why>
```

Keep it to what changed and why. The full "should this ship" analysis
(shadow evidence, sample size, pre-registered decision rule) is a Task 6+
concern (candidate model promotion is explicitly not implemented as part of
this change) — this file only needs to say, permanently, "as of this
version bump, here is what changed and when," so a future row's
`model_version` can always be traced back to a real, dated explanation.

## mlb_hr_v4 — 2026-08-23
supersedes: mlb_hr_v3
commit: (this commit)
what changed: the 0.12 meatball slice of the `pitcher_damage` sub-score now
reads `meatball_pct_vs_hand` — the starter's middle-middle rate against THIS
bat's side — instead of `pitcher_meatball_pct`, his rate against everybody.
The `pitcher_meatball_high` gate in `apply_decision_engine_v31` (part of the
`conversion_override` condition) does the same. Both resolve through one new
helper, `meatball_vs_hand()`, which is switch-hitter aware and falls back to
the overall rate whenever a side has under 150 tracked pitches, so an arm with
no usable split scores exactly as it did before.

**No weight moved.** `MODEL_WEIGHTS["hr_blend"]` is byte-identical and still
sums to 1.00; the standing rule that no `hr_blend` weight moves before roadmap
9c (~2026-09-22) is intact. This bump is here because the registry's rule is
about NUMBERS, not weights — "bump if and only if the change could alter the
numeric output for at least one historical input" — and feeding a different
rate into an unchanged weight does exactly that. A rule that only fired on
weight edits would have let this through unlabeled.

Why at all: Donovan, 2026-08-23 — "meat ball percent needs to be used in hr
for sure hand splits and everything." `pitcher_meatball_pct` had been
published on every slate row since it was added and read by one 0.12 slice, as
a single number identical against a lefty and a righty. An arm who can bury a
slider against same-side bats and has nothing but a straight fastball to the
other side does not leave the heart of the plate open equally to both.
Averaging the two hides the matchup. The split costs no new network call — the
Statcast frame `build_pitcher_advanced_stats` already pulls carries `stand`,
which the pull-air block a few lines below has been reading for months.

Also landed, and deliberately NOT part of this version: `meatball_fit_score`
(+ `_status`, `_note`, `meatball_edge_pp`). That is the genuinely new signal —
the meatball EDGE between sides crossed with whether this bat punishes a
mistake — and it is worth **zero points** in `hr_raw`. It ships as a published,
archived column so that in a few weeks the question "holding `hr_score` fixed,
do high-fit bats homer more often?" can be answered off real graded nights. If
the answer is no it gets deleted. Same path `personal_shape_match` took, same
reason. `config_hash` is unchanged by it; it is not a scoring input.

## mlb_hr_v6 + mlb_pickmap_v4 — 2026-12-15
supersedes: mlb_hr_v4 (v5 is `hr_matchup`'s, so the next free number), mlb_pickmap_v3
commit: (this commit)
what changed (the MLB model audit; no `hr_blend` weight moved):
- **His own last season is the shrink target.** `season_power`'s ISO, HR/PA and
  SLG were shrunk toward LEAGUE by this season's PA, so a star back from a
  month on the IL read as a league-average bat. `shrink_to_prior` /
  `hitter_power_shrunk` shrink toward his prior season (itself shrunk toward
  league by its own sample) when he had 200+ PA in it; a man with no real prior
  gets exactly the old league shrink. One statsapi read a hitter a season
  (`get_prior_season_hitting`, cached).
- **The starter's HR/9, FIP and wOBA against are shrunk by innings**
  (`pitcher_rates_shrunk`, K = 60 IP) toward his prior season (40+ IP) else
  league. A 4-IP first start with 2 HR no longer maxes the HR/9 term; a 0-IP
  arm reads his record, not the 1.10 default (nor the 0.000 wOBA an empty line
  computed). Unknown innings (a failed read) = the raw rates, as before.
  Published per row as `pitcher_*_shrunk`; the moneyline bot reads
  `pitcher_fip_shrunk` (its own `mlb_moneyline_v2`).
- **The BvP window is the 730 days it said** (it was clamped to this season).
  The part before this season is pulled once a season per batter
  (`bvp_prior_rows`) and joined to the daily season pull.
- **pickmap v4:** the board's HR leg is `hr_rate_shrunk` (HR/PA shrunk toward
  his prior) instead of the raw season HR count; TOP/HR's tier-1 pool admits a
  man with a real prior season under 15 PA; the legacy TOP ISO floor reads the
  same shrunk ISO. The HR overlay's power tier (`hr_tiers.py`, `hr_overlay_v3`)
  reads `season_iso_shrunk`.
Replay (board leg only; the hr_score changes need the full pipeline): the 26
pregame logs on the data branch (09-27 to 10-28, 55 graded games, 2025 priors
batch-read): TOP 12 -> 12 homers, HR slot 5 -> 9, 22 of 110 picks changed.
Thin; judge on 2027 nights.

## The weather snapshot, both sports — 2026-12-25

One reader, `bots/weather_nws.py`, one source (the National Weather Service, public data, no key) and one shape. Each game's
forecast is read before it starts, stored with the board, and is what scored. Every key is always there; None = not known.

| Key | What it is |
|---|---|
| `taken_at`, `source` | when it was read (UTC) and `"nws"`; both None when there is no forecast |
| `temp_f`, `feels_like_f`, `humidity_pct` | averages over the hours |
| `wind_mph`, `wind_deg`, `gust_mph` | steady wind, the direction it blows FROM (0 = north), gusts when given |
| `rain_chance` | percent, the highest over the hours, when given |
| `rain_mm`, `snow_cm` | amounts over the hours |
| `hours` | hours covered from the start: football 4, baseball 1 (first pitch) |
| `indoors`, `roof` | dome or closed roof, and how that was decided |
| `none` | why there is no forecast ("indoors", "too far out", "no forecast: outside the service's area" ...), else None |

| Sport | On the board | Kept per run |
|---|---|---|
| Football | `nfl_week.json` and `nfl_next_week.json`: `games[].forecast` | the prediction log's first line and `nfl_meta.json` `run_meta`: `game_forecasts` by game id |
| Baseball | `today_run_meta.json` and `tomorrow_run_meta.json`: `game_forecasts` by game_pk; the scores' inputs stay on each row as `weather_*` | the prediction log's first line: `game_forecasts` |

A game outside the United States, Toronto's home games included, has no forecast and no adjustment. A snapshot under an hour
old is used again. Baseball read Open-Meteo until now (its free service is for non-commercial use) with OpenWeatherMap behind
it; both are gone. The `weather_*` fields keep their names, units and first-pitch hour, with two shifts to know when comparing
rows across the change: `weather_precip_chance` was an hourly figure and is now the service's own, which covers a longer block
of hours; and Toronto's weather is now empty. `weather_source` says which one a row used.

## nfl_recyds_v5 + nfl_rec_v4 — 2026-12-25

A wind term on receiving yards and receptions, off the forecast stored before kickoff: nothing up to 10 mph, then -7.5 and
-6.3 points of the composite per extra 10 mph, at most 5 points, zero indoors or with no forecast. Fitted on 2023-25 with the
day-before forecast, checked on 2026 weeks 1-15. The 2025 row uses a term fitted on 2023-24 only. Top picks a week that hit:

| Lane | Season | Top 1 | Top 5 | Top 10 | Top 10 in 10+ mph | Top 10, calm open air | Shipped |
|---|---|---|---|---|---|---|---|
| Receiving yards 100+ | 2025 | 6 -> 7 of 18 | 20 -> 22 of 90 | 34 -> 34 of 180 | 4 of 30 -> 2 of 16 | 15 of 72 -> 16 of 82 | yes |
| | 2026 | 9 -> 9 of 15 | 25 -> 24 of 75 | 46 -> 48 of 150 | 6 of 29 -> 4 of 20 | 19 of 51 -> 20 of 55 | |
| Receptions 4+ | 2025 | 14 -> 16 of 18 | 70 -> 74 of 90 | 139 -> 138 of 180 | 21 of 33 -> 16 of 26 | 50 of 67 -> 52 of 70 | yes |
| | 2026 | 14 -> 14 of 15 | 61 -> 61 of 75 | 116 -> 119 of 150 | 18 of 31 -> 13 of 20 | 39 of 50 -> 42 of 54 | |
| Passing yards 300+ | 2025 | 5 -> 5 of 18 | 22 -> 22 of 90 | 35 -> 35 of 180 | 4 of 33 -> 3 of 28 | 15 of 73 -> 16 of 76 | no |
| | 2026 | 9 -> 9 of 15 | 23 -> 23 of 75 | 35 -> 34 of 150 | 2 of 30 -> 1 of 27 | 15 of 52 -> 15 of 54 | |
| Touchdowns, wind and rain | 2025 | 15 -> 14 of 18 | 53 -> 52 of 90 | 96 -> 94 of 180 | 14 of 27 -> 11 of 24 | 38 of 68 -> 39 of 71 | no |
| | 2026 | 12 -> 12 of 15 | 56 -> 56 of 75 | 105 -> 106 of 150 | 15 of 23 -> 12 of 18 | 39 of 51 -> 41 of 54 | |

Small gains, and luck can make them: with the same term dealt to random open-air games, 2026 receiving yards does as well 61%
of the time and receptions 25%. The effect on the stat is firm in the fit; the gain in picks is not proven. Hockey and
basketball are indoors: nothing to add.

## nfl_kickpts_v3 — 2026-12-25

`kick_env` (8% of the kicking score) is indoors minus wind. The schedule file writes wind after a game, so every live week
was scored with 0 mph, and a retractable roof not announced yet read as outdoors. Now `bots/nfl/nfl_weather.py` reads a
forecast from the National Weather Service before each kickoff, stores it on the game row and in the run's prediction log,
and scores from what it stored. No forecast = a typical open-air wind (8.5 mph), never 0. A retractable roof goes by its
announced state, else closed (279 of 325 games since 2019).

Replay, as it ran (wind 0) against the day-before forecast (National Blend of Models archive), kickers reaching 6+ points:

| Season | Top 1 | Top 5 | Top 10 |
|---|---|---|---|
| 2025 | 11 -> 13 of 18 | 68 -> 66 of 90 | 127 -> 125 of 180 |
| 2026 weeks 1-15 | 11 -> 12 of 15 | 51 -> 51 of 75 | 101 -> 103 of 150 |

A repaired input, not a proven gain.

## mlb_hr_v7 + mlb_top_v3 + mlb_overall_v3 — 2026-12-25

`PARK_CF_BEARING` (which way each park faces) was a hand-made table, more than 45 degrees off at 18 of 27 parks. It is now the
league's own venue record. On 2026 games with 8+ mph wind it names the direction as the park reported it 620 times of 867, up
from 397. No weight moved: weather is still about 3% of the home run score.

Replay on the 2026 graded boards, the same day-before forecast under the old and the new directions, picks that homered:
April to July top 1 / 5 / 10 went 14 -> 11 of 48, 53 -> 50 of 240, 105 -> 104 of 480; August and September 19 -> 18 of 58,
80 -> 78 of 290, 136 -> 136 of 580. The directions are right; the picks did not get better for it.

**Refitted weather terms: tried, not shipped.** Fitted on games to July 31 (home runs +11% per 10 degrees and +7% per 10 mph
blowing out; total bases +4% and +2%), checked on August and September:

| Term | Top 1 | Top 5 | Top 10 |
|---|---|---|---|
| Home runs, temperature and wind, at most 4 points | 19 -> 17 of 58 | 80 -> 82 of 290 | 136 -> 135 of 580 |
| Home runs, wind only, temperature left as it is | 19 -> 20 | 80 -> 78 | 136 -> 135 |
| Total bases, temperature and wind | 30 -> 30 | 137 -> 133 | 274 -> 272 |

The spring temperature effect was gone in August and September (+0.3% per 10 degrees), and those months hold no cold games, so
a cold-weather term could not be checked at all. Refit after April and May 2027.

## mlb_pickmap_v5_tiers — 2026-12-19 (BUILT, OFF: MLB_TIER_PICKS=on turns it on)
supersedes: nothing yet (mlb_pickmap_v4 is what runs; this is a second pick map beside it)
what is built (the site's claude/BASEBALL-DEEP-DIVE-2026-12-19.md, every starter of all 2,430 games of 2026):
- `bots/mlb_tiers.py`: the whole-board rule, one voice with the site's `lib/mlb/tiers.js` (`tests/fixtures/mlb_tier_cases.json` is byte-identical to the
  site's `scripts/fixtures/mlb-tier-cases.json`, sha256 pinned in both, run by `tests/test_mlb_tiers.py`). Four lanes (HR, HIT, HRR, TB), tier 1 / tier 2
  from twelve pregame inputs, an unknown never passes a part, ONE PICK A CLUB A LANE (best tier 1, else best tier 2, else nobody), the order inside a club
  is the lane's own key. A change to a cutoff is made in both repos in the same sitting, the site first.
- `bots/mlb_tier_inputs.py`: builds the twelve inputs for every starting hitter, strictly pregame, from the batted-ball files (`bbe_<day>.jsonl`), MLB's
  box scores, last season's totals and the posted lineups. INCREMENTAL: a seed replays the batted balls since 2024 once, then each day adds one day to a
  gzip JSON state (about 0.3 MB at the end of a season). CLI: `seed`, `advance --day`, `slate --day`. A doubleheader's second game reads the day's one state.
- `bots/mlb_dashboard.py build_team_lane_role_map`: the pick map. It gives the existing role words (lane HR -> `HR`, with `TOP` on the better of the game's
  two clubs' HR picks; HIT -> `HIT`; HRR -> `HRR`; TB -> `CONTACT`), and stamps `tier_hr / tier_hit / tier_hrr / tier_tb` (1, 2 or null) and
  `pick_rule` = `mlb-tier-picks-v1` on every row it read. `model_registry.model_versions_snapshot()` says `mlb_pickmap_v5_tiers` while the switch is on;
  `MODEL_VERSIONS["picks"]` stays `mlb_pickmap_v4`. The pick lock (`freeze_roles_at_first_pitch`, the old lock lifted out of `main()` unchanged) freezes
  the roles AND the tier fields at first pitch; nothing locked is rewritten.
what it does NOT do: no price (baseball has no regular-season price on file: the Card plays no baseball until April's prices set a band), no WATCH tier, a
read that fails names NOBODY (never the old map in its place), no workflow runs `seed` / `advance` yet (the state has to be published by one before the
switch is turned on).
MUST BE VERIFIED ON OPENING WEEK (none of it can be proved in the offseason): (1) the first `slate` run reads posted lineups and probable pitchers for most
games, and says how many clubs had no posted lineup (a club with none has no hitter, so no pick); (2) inputs coverage: `opp_rapg` is unknown for a club's first
10 games and `park_pre` below 30 games (last season's count and this season's together), `m_hr` needs 40 batted balls to the starter's side or 40 in all (April
has many starters with neither: the HR matchup part fails and the man can be tier 2 at best); (3) the scratched probable pitcher: the inputs read the probable,
the deep dive's numbers were against the pitcher who started; (4) runtime and the state's size on a real morning, and that yesterday's `bbe_<day>.jsonl` and
box scores are there when `advance` runs (a missing batted-ball day is listed in the state's `bbe_missing`, never hidden); (5) the first week's picks against
the deep dive's rates (HR tier 1 22.4% one a club, HIT 70.0%, HRR 56.4%, TB 45.2%: judge only on games after 2026-12-19, in-sample cutoffs).

---

*This registry (`bots/model_registry.py`, this document, `run_id` stamping,
the prediction/outcome logs) was implemented 2026-08-21 as an additive
reliability change — Tasks 1–5 of the reviewed `DASH_ROADMAP.md`. It changes
no MLB scoring formula, no `MODEL_WEIGHTS` value, and no site behavior.*

*`config_hash` (`bots/config_fingerprint.py`, the "config_hash" section
above, the `HitterRecord.config_hash` field, `prediction_of_record`'s
`config_hash` key, `eval_report.py`'s CONFIG PROVENANCE section and
`--config-hash` flag) was added 2026-08-21, prompted by an adversarial
review of `eval_report.py` that flagged unstamped `model_version` drift as
the highest-priority provenance gap before eval numbers should be trusted
to justify a weight change. Provenance-only: a direct before/after scoring
comparison on an identical synthetic 60-hitter slate (commit `266d458` vs.
this change, 1,320 score values across 22 fields) showed zero mismatches.*

---

## NHL residual scan (`bots/nhl_residual_scan.py`, 2026-10-18)

Research only; changes no score, weight or file the site reads. Asks the HR side's `missed_signals.py` question of the goal board:
among skaters the score rated the same (deciles of the score within a night), what still separates the ones who scored? Per field:
stratified high-vs-low lift in goal rate (percentage points), Wilson and night-bootstrap intervals, permutation p, Benjamini-Hochberg
q. A TREND section tests usage rising vs falling (a leg now minus the same leg 4 appearances earlier, earlier rows only); it is
NOT TESTABLE until enough skaters have 5+ nights. Verdicts: `holds in both seasons` (same sign, q <= 0.1, lift >= 2 points in both;
the only case worth a shadow) / `only one season` / `one short season: cannot confirm` (the honest default: lamp_goal_log began
2026-09-25 and there is no second season) / `no signal`. Not in the site export, so not tested: opponent GA/G, back-to-back,
lineup known, power play, xG, rest days. A second season is passed with `--prior-season <file>` in the same row schema as
`lamp_goal_log_export.json`. Run: `python3 bots/nhl_residual_scan.py --data public/data/current`. Runs after the harness in
`model-harness.yml` with `continue-on-error`.
