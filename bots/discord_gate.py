"""THE SWITCH for the bot's own Discord posts (2026-12-22).

The website is the one voice on Discord for every sport, so the bot's own posts are OFF unless the environment
variable BOT_DISCORD_POSTS is `on`. Every bot sender asks here first. When it says no, the sender sends nothing,
reports nothing sent, and writes no "already posted" mark.
"""
from __future__ import annotations

import os

SWITCH = "BOT_DISCORD_POSTS"


def discord_posts_on(env=os.environ) -> bool:
    return str(env.get(SWITCH, "")).lower() == "on"


def posts_allowed(what: str) -> bool:
    """What a sender calls: True to go ahead; otherwise one plain line in the run log and False."""
    if discord_posts_on():
        return True
    print(f"discord: {what} skipped, the switch {SWITCH} is not on")
    return False
