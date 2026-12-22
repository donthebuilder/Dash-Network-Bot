# DASH Network bot: rules for Claude Code

This repo is the bot for DASH Network. It builds the baseball (MOONSHOT) and football (TUDDY) models and every sport's data files, seals the files that
name a pick, and publishes them to the `data` branch. The site (a separate Next.js repo) reads that branch and does everything a visitor, a Discord
room or a social account sees. The hockey (LAMP) and basketball (BUCKETS) models live in the site.

## Start here
1. Read `docs/HARNESS.md`: the areas, the tests that hold each, every workflow and its state, and what is shared with the site. It is GENERATED from
   `scripts/harness_map.json`; edit the map, never the page.
2. `git fetch && git status`. If there are uncommitted changes you did not make, say so before shipping anything.
3. `docs/MODELS.md` is the model changelog. A model change is a new version there and in `bots/model_registry.py`.

## How to work
- Never invent data: no made-up stats, scores, odds or results. Test data is labelled as test data.
- Model records are never rewritten. A new model is a new version with new rows. Nothing pregame is written at or after the start.
- Fix a problem where it starts, not downstream.
- The bot posts nothing to X or Threads. Its own Discord posts (MLB) are OFF by default behind one switch, `BOT_DISCORD_POSTS` (`bots/discord_gate.py`):
  the website is the one voice on Discord. To turn them back on, add `BOT_DISCORD_POSTS: on` to a workflow's env. A new sender asks the gate.
- Jobs run on GitHub Actions, never on a laptop. In an outage, by hand: `python3 scripts/run_local.py` lists every workflow, `--run <workflow>` prints
  its commands. It runs nothing itself.
- Never print or commit a secret. Workflows name secrets; nothing else does.

## One voice with the site
- Four case tables are the SAME FILE in both repos (`docs/HARNESS.md`, "Shared with the site"). A case changes in both repos in the same sitting, and
  THE SITE SHIPS FIRST. Each side pins the file's sha256.
- A seal-list change touches `.github/scripts/seal_data.sh`, `bots/sealed_data.py` and the site's `lib/data/sealed.js`. A file on no list is sealed by
  default; the site must list a name before the bot seals it, or every page that reads it gets a 404.
- A man who is not going to play is never called: `bots/availability.py` is the one rule.

## Tests
- `bash scripts/run_tests.sh` runs every test the way CI does. `bash scripts/run_tests.sh nfl` runs one area.
- A new test file goes in ONE area in `scripts/harness_map.json`; a new workflow gets a line there. Then `python3 scripts/harness.py --write`.
  `tests/test_harness_map.py` fails until both are done.
- CI (`.github/workflows/tests.yml`) runs on a change to `bots/`, `tests/`, `scripts/` or `.github/`.

## Git
- Stage explicit paths only. Never `git add -A`. Never amend or force-push a pushed commit.
- This repo is public: nothing private goes in a file, a commit message or a test name.
