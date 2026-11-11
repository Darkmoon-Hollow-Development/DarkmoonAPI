"""Tests for the mute and warning-clear database methods.

Needs aiosqlite (same pin as requirements.txt). Skips itself when it is missing:
python3 tests/test_db_mutes.py
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import aiosqlite  # noqa: F401
except ImportError:
    aiosqlite = None

GUILD = 10
USER = 20
MOD = 30


def _with_db(coro):
    from emberbot import db as embot_db

    async def runner():
        database = await embot_db.init(":memory:")
        try:
            await coro(database)
        finally:
            await database.conn.close()

    asyncio.run(runner())


def _skip_without_aiosqlite(fn):
    if aiosqlite is None:
        def skipped():
            print(f"SKIP {fn.__name__}: aiosqlite not installed")
        skipped.__name__ = fn.__name__
        return skipped
    return fn


@_skip_without_aiosqlite
def test_add_and_get_mute():
    async def body(db):
        await db.add_mute(GUILD, USER, None, "spam", MOD)
        row = await db.get_mute(GUILD, USER)
        assert row == (None, "spam", MOD), row

    _with_db(body)


@_skip_without_aiosqlite
def test_add_mute_overwrites_existing():
    async def body(db):
        await db.add_mute(GUILD, USER, None, "first", MOD)
        await db.add_mute(GUILD, USER, 5000, "second", MOD + 1)
        row = await db.get_mute(GUILD, USER)
        assert row == (5000, "second", MOD + 1), row

    _with_db(body)


@_skip_without_aiosqlite
def test_permanent_mute_never_expires():
    async def body(db):
        await db.add_mute(GUILD, USER, None, None, MOD)
        assert await db.list_expired_mutes(10**12) == []

    _with_db(body)


@_skip_without_aiosqlite
def test_timed_mute_expires():
    async def body(db):
        await db.add_mute(GUILD, USER, 1000, "late", MOD)
        assert await db.list_expired_mutes(999) == []
        assert await db.list_expired_mutes(1000) == [(GUILD, USER, "late", MOD)]

    _with_db(body)


@_skip_without_aiosqlite
def test_remove_mute():
    async def body(db):
        await db.add_mute(GUILD, USER, None, None, MOD)
        assert await db.remove_mute(GUILD, USER) is True
        assert await db.get_mute(GUILD, USER) is None
        assert await db.remove_mute(GUILD, USER) is False

    _with_db(body)


@_skip_without_aiosqlite
def test_clear_warnings_counts_and_deactivates():
    async def body(db):
        await db.add_warning(GUILD, USER, MOD, "a")
        await db.add_warning(GUILD, USER, MOD, "b")
        await db.add_warning(GUILD, USER + 1, MOD, "other user")
        assert await db.clear_warnings(GUILD, USER) == 2
        assert await db.warning_count(GUILD, USER) == 0
        assert await db.warning_count(GUILD, USER + 1) == 1
        assert await db.clear_warnings(GUILD, USER) == 0

    _with_db(body)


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
