"""Tests for the dependency-free moderation rules.

Runnable without discord.py / pytest:  python3 tests/test_modrules.py
Also works under pytest if installed.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from emberbot.modrules import MUTE_DENY, can_moderate


class Role:
    def __init__(self, position: int) -> None:
        self.position = position

    def __lt__(self, other):
        return self.position < other.position

    def __le__(self, other):
        return self.position <= other.position

    def __gt__(self, other):
        return self.position > other.position

    def __ge__(self, other):
        return self.position >= other.position


class Guild:
    def __init__(self, owner_id: int) -> None:
        self.owner_id = owner_id


class Member:
    def __init__(self, uid: int, rank: int, guild: Guild, bot: bool = False) -> None:
        self.id = uid
        self.top_role = Role(rank)
        self.guild = guild
        self.bot = bot


OWNER_ID = 1
GUILD = Guild(OWNER_ID)
BOT = Member(99, 50, GUILD, bot=True)
OWNER = Member(OWNER_ID, 100, GUILD)
ADMIN = Member(2, 40, GUILD)
MOD = Member(3, 30, GUILD)
MEMBER = Member(4, 10, GUILD)


def test_allows_lower_ranked_target():
    assert can_moderate(MOD, MEMBER, BOT) is None


def test_refuses_self():
    assert can_moderate(MOD, MOD, BOT) is not None


def test_refuses_the_bot_itself():
    assert can_moderate(MOD, BOT, BOT) is not None


def test_refuses_guild_owner():
    assert can_moderate(ADMIN, OWNER, BOT) is not None


def test_refuses_equal_rank():
    peer = Member(5, 30, GUILD)
    assert can_moderate(MOD, peer, BOT) is not None


def test_refuses_higher_rank():
    assert can_moderate(MOD, ADMIN, BOT) is not None


def test_owner_actor_bypasses_rank():
    assert can_moderate(OWNER, ADMIN, BOT) is None


def test_refuses_target_above_bot():
    tall = Member(6, 60, GUILD)
    assert can_moderate(OWNER, tall, BOT) is not None


def test_mute_deny_names():
    assert set(MUTE_DENY) == {
        "send_messages",
        "send_messages_in_threads",
        "create_public_threads",
        "create_private_threads",
        "add_reactions",
        "speak",
    }


def _run():
    funcs = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failures = 0
    for fn in funcs:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"FAIL {fn.__name__}: {e}")
        except Exception as e:  # noqa: BLE001
            failures += 1
            print(f"ERROR {fn.__name__}: {type(e).__name__}: {e}")
    print(f"\n{len(funcs) - failures}/{len(funcs)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(_run())
