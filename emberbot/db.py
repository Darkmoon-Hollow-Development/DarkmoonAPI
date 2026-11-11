import json
import logging
import time
from typing import Any, Iterable, Optional

import aiosqlite

log = logging.getLogger("emberbot.db")


SCHEMA = """
CREATE TABLE IF NOT EXISTS guild_config (
    guild_id INTEGER NOT NULL,
    key      TEXT    NOT NULL,
    value    TEXT,
    PRIMARY KEY (guild_id, key)
);

CREATE TABLE IF NOT EXISTS warnings (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id     INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    moderator_id INTEGER NOT NULL,
    reason       TEXT,
    created_at   INTEGER NOT NULL,
    active       INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_warnings_guild_user_active
    ON warnings(guild_id, user_id, active);

CREATE TABLE IF NOT EXISTS mod_actions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id     INTEGER NOT NULL,
    action       TEXT NOT NULL,
    target_id    INTEGER,
    moderator_id INTEGER NOT NULL,
    reason       TEXT,
    metadata     TEXT,
    created_at   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mod_actions_guild_target
    ON mod_actions(guild_id, target_id);

CREATE TABLE IF NOT EXISTS welcome_templates (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id  INTEGER NOT NULL,
    template  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS leave_templates (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id  INTEGER NOT NULL,
    template  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS warn_escalations (
    guild_id      INTEGER NOT NULL,
    warn_count    INTEGER NOT NULL,
    action        TEXT NOT NULL,
    duration_secs INTEGER,
    PRIMARY KEY (guild_id, warn_count)
);

CREATE TABLE IF NOT EXISTS reaction_roles (
    guild_id   INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    emoji      TEXT    NOT NULL,
    role_id    INTEGER NOT NULL,
    PRIMARY KEY (message_id, emoji)
);
CREATE INDEX IF NOT EXISTS idx_rr_guild ON reaction_roles(guild_id);

CREATE TABLE IF NOT EXISTS tags (
    guild_id   INTEGER NOT NULL,
    name       TEXT    NOT NULL COLLATE NOCASE,
    content    TEXT    NOT NULL,
    author_id  INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    uses       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, name)
);

CREATE TABLE IF NOT EXISTS user_stats (
    guild_id          INTEGER NOT NULL,
    user_id           INTEGER NOT NULL,
    message_count     INTEGER NOT NULL DEFAULT 0,
    first_message_at  INTEGER,
    last_message_at   INTEGER,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS temp_bans (
    guild_id     INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    expires_at   INTEGER NOT NULL,
    reason       TEXT,
    moderator_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_temp_bans_expires ON temp_bans(expires_at);

CREATE TABLE IF NOT EXISTS notes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id   INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    author_id  INTEGER NOT NULL,
    content    TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notes_guild_user ON notes(guild_id, user_id);

CREATE TABLE IF NOT EXISTS mutes (
    guild_id     INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    expires_at   INTEGER,
    reason       TEXT,
    moderator_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_mutes_expires ON mutes(expires_at);
"""


DEFAULT_ESCALATIONS = [
    (3, "timeout", 3600),
    (5, "kick", None),
    (7, "ban", None),
]


class Database:
    def __init__(self, conn: aiosqlite.Connection) -> None:
        self.conn = conn

    async def execute(self, sql: str, params: Iterable[Any] = ()) -> None:
        await self.conn.execute(sql, params)
        await self.conn.commit()

    async def fetch_one(self, sql: str, params: Iterable[Any] = ()) -> Optional[tuple]:
        async with self.conn.execute(sql, params) as cur:
            return await cur.fetchone()

    async def fetch_all(self, sql: str, params: Iterable[Any] = ()) -> list[tuple]:
        async with self.conn.execute(sql, params) as cur:
            return list(await cur.fetchall())

    async def execute_returning_id(self, sql: str, params: Iterable[Any] = ()) -> int:
        async with self.conn.execute(sql, params) as cur:
            await self.conn.commit()
            return cur.lastrowid or 0

    async def get_config(self, guild_id: int, key: str, default: Optional[str] = None) -> Optional[str]:
        row = await self.fetch_one(
            "SELECT value FROM guild_config WHERE guild_id=? AND key=?",
            (guild_id, key),
        )
        return row[0] if row else default

    async def set_config(self, guild_id: int, key: str, value: Optional[str]) -> None:
        if value is None:
            await self.execute(
                "DELETE FROM guild_config WHERE guild_id=? AND key=?",
                (guild_id, key),
            )
        else:
            await self.execute(
                "INSERT INTO guild_config(guild_id,key,value) VALUES(?,?,?) "
                "ON CONFLICT(guild_id,key) DO UPDATE SET value=excluded.value",
                (guild_id, key, value),
            )

    async def add_warning(
        self,
        guild_id: int,
        user_id: int,
        moderator_id: int,
        reason: Optional[str],
    ) -> int:
        return await self.execute_returning_id(
            "INSERT INTO warnings(guild_id,user_id,moderator_id,reason,created_at) "
            "VALUES(?,?,?,?,?)",
            (guild_id, user_id, moderator_id, reason, int(time.time())),
        )

    async def active_warnings(self, guild_id: int, user_id: int) -> list[tuple]:
        return await self.fetch_all(
            "SELECT id, moderator_id, reason, created_at FROM warnings "
            "WHERE guild_id=? AND user_id=? AND active=1 ORDER BY id ASC",
            (guild_id, user_id),
        )

    async def warning_count(self, guild_id: int, user_id: int) -> int:
        row = await self.fetch_one(
            "SELECT COUNT(*) FROM warnings WHERE guild_id=? AND user_id=? AND active=1",
            (guild_id, user_id),
        )
        return int(row[0]) if row else 0

    async def deactivate_warning(self, guild_id: int, warn_id: int) -> bool:
        async with self.conn.execute(
            "UPDATE warnings SET active=0 WHERE id=? AND guild_id=? AND active=1",
            (warn_id, guild_id),
        ) as cur:
            await self.conn.commit()
            return cur.rowcount > 0

    async def clear_warnings(self, guild_id: int, user_id: int) -> int:
        async with self.conn.execute(
            "UPDATE warnings SET active=0 WHERE guild_id=? AND user_id=? AND active=1",
            (guild_id, user_id),
        ) as cur:
            await self.conn.commit()
            return cur.rowcount

    async def record_action(
        self,
        guild_id: int,
        action: str,
        moderator_id: int,
        target_id: Optional[int] = None,
        reason: Optional[str] = None,
        metadata: Optional[dict] = None,
    ) -> int:
        meta = json.dumps(metadata) if metadata else None
        return await self.execute_returning_id(
            "INSERT INTO mod_actions(guild_id,action,target_id,moderator_id,reason,metadata,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (guild_id, action, target_id, moderator_id, reason, meta, int(time.time())),
        )

    async def get_escalation(self, guild_id: int, warn_count: int) -> Optional[tuple]:
        return await self.fetch_one(
            "SELECT action, duration_secs FROM warn_escalations "
            "WHERE guild_id=? AND warn_count<=? "
            "ORDER BY warn_count DESC LIMIT 1",
            (guild_id, warn_count),
        )

    async def list_escalations(self, guild_id: int) -> list[tuple]:
        return await self.fetch_all(
            "SELECT warn_count, action, duration_secs FROM warn_escalations "
            "WHERE guild_id=? ORDER BY warn_count ASC",
            (guild_id,),
        )

    async def set_escalation(
        self, guild_id: int, warn_count: int, action: str, duration_secs: Optional[int]
    ) -> None:
        await self.execute(
            "INSERT INTO warn_escalations(guild_id,warn_count,action,duration_secs) "
            "VALUES(?,?,?,?) ON CONFLICT(guild_id,warn_count) DO UPDATE SET "
            "action=excluded.action, duration_secs=excluded.duration_secs",
            (guild_id, warn_count, action, duration_secs),
        )

    async def seed_defaults_if_empty(self, guild_id: int) -> None:
        row = await self.fetch_one(
            "SELECT COUNT(*) FROM warn_escalations WHERE guild_id=?",
            (guild_id,),
        )
        if row and row[0] > 0:
            return
        for count, action, dur in DEFAULT_ESCALATIONS:
            await self.set_escalation(guild_id, count, action, dur)

    async def add_welcome_template(self, guild_id: int, template: str) -> int:
        return await self.execute_returning_id(
            "INSERT INTO welcome_templates(guild_id,template) VALUES(?,?)",
            (guild_id, template),
        )

    async def list_welcome_templates(self, guild_id: int) -> list[tuple]:
        return await self.fetch_all(
            "SELECT id, template FROM welcome_templates WHERE guild_id=? ORDER BY id",
            (guild_id,),
        )

    async def remove_welcome_template(self, guild_id: int, tpl_id: int) -> bool:
        async with self.conn.execute(
            "DELETE FROM welcome_templates WHERE guild_id=? AND id=?",
            (guild_id, tpl_id),
        ) as cur:
            await self.conn.commit()
            return cur.rowcount > 0

    async def add_leave_template(self, guild_id: int, template: str) -> int:
        return await self.execute_returning_id(
            "INSERT INTO leave_templates(guild_id,template) VALUES(?,?)",
            (guild_id, template),
        )

    async def list_leave_templates(self, guild_id: int) -> list[tuple]:
        return await self.fetch_all(
            "SELECT id, template FROM leave_templates WHERE guild_id=? ORDER BY id",
            (guild_id,),
        )

    async def remove_leave_template(self, guild_id: int, tpl_id: int) -> bool:
        async with self.conn.execute(
            "DELETE FROM leave_templates WHERE guild_id=? AND id=?",
            (guild_id, tpl_id),
        ) as cur:
            await self.conn.commit()
            return cur.rowcount > 0

    async def add_reaction_role(
        self, guild_id: int, channel_id: int, message_id: int, emoji: str, role_id: int
    ) -> None:
        await self.execute(
            "INSERT INTO reaction_roles(guild_id,channel_id,message_id,emoji,role_id) "
            "VALUES(?,?,?,?,?) ON CONFLICT(message_id,emoji) DO UPDATE SET "
            "role_id=excluded.role_id, channel_id=excluded.channel_id",
            (guild_id, channel_id, message_id, emoji, role_id),
        )

    async def remove_reaction_role(self, message_id: int, emoji: str) -> bool:
        async with self.conn.execute(
            "DELETE FROM reaction_roles WHERE message_id=? AND emoji=?",
            (message_id, emoji),
        ) as cur:
            await self.conn.commit()
            return cur.rowcount > 0

    async def get_reaction_role(self, message_id: int, emoji: str) -> Optional[tuple]:
        return await self.fetch_one(
            "SELECT guild_id, role_id FROM reaction_roles WHERE message_id=? AND emoji=?",
            (message_id, emoji),
        )

    async def list_reaction_roles(self, guild_id: int) -> list[tuple]:
        return await self.fetch_all(
            "SELECT channel_id, message_id, emoji, role_id FROM reaction_roles "
            "WHERE guild_id=? ORDER BY message_id, emoji",
            (guild_id,),
        )

    async def get_tag(self, guild_id: int, name: str) -> Optional[tuple]:
        return await self.fetch_one(
            "SELECT content, author_id, created_at, updated_at, uses FROM tags "
            "WHERE guild_id=? AND name=?",
            (guild_id, name),
        )

    async def create_tag(self, guild_id: int, name: str, content: str, author_id: int) -> bool:
        now = int(time.time())
        try:
            await self.execute(
                "INSERT INTO tags(guild_id,name,content,author_id,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?)",
                (guild_id, name, content, author_id, now, now),
            )
            return True
        except aiosqlite.IntegrityError:
            return False

    async def edit_tag(self, guild_id: int, name: str, content: str) -> bool:
        async with self.conn.execute(
            "UPDATE tags SET content=?, updated_at=? WHERE guild_id=? AND name=?",
            (content, int(time.time()), guild_id, name),
        ) as cur:
            await self.conn.commit()
            return cur.rowcount > 0

    async def delete_tag(self, guild_id: int, name: str) -> bool:
        async with self.conn.execute(
            "DELETE FROM tags WHERE guild_id=? AND name=?",
            (guild_id, name),
        ) as cur:
            await self.conn.commit()
            return cur.rowcount > 0

    async def list_tags(self, guild_id: int) -> list[tuple]:
        return await self.fetch_all(
            "SELECT name, uses FROM tags WHERE guild_id=? ORDER BY name COLLATE NOCASE",
            (guild_id,),
        )

    async def bump_tag_uses(self, guild_id: int, name: str) -> None:
        await self.execute(
            "UPDATE tags SET uses=uses+1 WHERE guild_id=? AND name=?",
            (guild_id, name),
        )

    async def bump_user_message_count(self, guild_id: int, user_id: int) -> None:
        now = int(time.time())
        await self.execute(
            "INSERT INTO user_stats(guild_id, user_id, message_count, first_message_at, last_message_at) "
            "VALUES(?, ?, 1, ?, ?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET "
            "message_count = message_count + 1, "
            "last_message_at = excluded.last_message_at",
            (guild_id, user_id, now, now),
        )

    async def get_user_stats(self, guild_id: int, user_id: int) -> Optional[tuple]:
        return await self.fetch_one(
            "SELECT message_count, first_message_at, last_message_at "
            "FROM user_stats WHERE guild_id=? AND user_id=?",
            (guild_id, user_id),
        )

    async def add_temp_ban(
        self, guild_id: int, user_id: int, expires_at: int,
        reason: Optional[str], moderator_id: int,
    ) -> None:
        await self.execute(
            "INSERT INTO temp_bans(guild_id, user_id, expires_at, reason, moderator_id) "
            "VALUES(?,?,?,?,?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET "
            "expires_at=excluded.expires_at, reason=excluded.reason, "
            "moderator_id=excluded.moderator_id",
            (guild_id, user_id, expires_at, reason, moderator_id),
        )

    async def remove_temp_ban(self, guild_id: int, user_id: int) -> bool:
        async with self.conn.execute(
            "DELETE FROM temp_bans WHERE guild_id=? AND user_id=?",
            (guild_id, user_id),
        ) as cur:
            await self.conn.commit()
            return cur.rowcount > 0

    async def list_expired_temp_bans(self, now_ts: int) -> list[tuple]:
        return await self.fetch_all(
            "SELECT guild_id, user_id, reason, moderator_id "
            "FROM temp_bans WHERE expires_at <= ?",
            (now_ts,),
        )

    async def add_mute(
        self, guild_id: int, user_id: int, expires_at: Optional[int],
        reason: Optional[str], moderator_id: int,
    ) -> None:
        await self.execute(
            "INSERT INTO mutes(guild_id, user_id, expires_at, reason, moderator_id) "
            "VALUES(?,?,?,?,?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET "
            "expires_at=excluded.expires_at, reason=excluded.reason, "
            "moderator_id=excluded.moderator_id",
            (guild_id, user_id, expires_at, reason, moderator_id),
        )

    async def get_mute(self, guild_id: int, user_id: int) -> Optional[tuple]:
        return await self.fetch_one(
            "SELECT expires_at, reason, moderator_id FROM mutes WHERE guild_id=? AND user_id=?",
            (guild_id, user_id),
        )

    async def remove_mute(self, guild_id: int, user_id: int) -> bool:
        async with self.conn.execute(
            "DELETE FROM mutes WHERE guild_id=? AND user_id=?",
            (guild_id, user_id),
        ) as cur:
            await self.conn.commit()
            return cur.rowcount > 0

    async def list_expired_mutes(self, now_ts: int) -> list[tuple]:
        return await self.fetch_all(
            "SELECT guild_id, user_id, reason, moderator_id "
            "FROM mutes WHERE expires_at IS NOT NULL AND expires_at <= ?",
            (now_ts,),
        )

    async def add_note(self, guild_id: int, user_id: int, author_id: int, content: str) -> int:
        return await self.execute_returning_id(
            "INSERT INTO notes(guild_id, user_id, author_id, content, created_at) "
            "VALUES(?,?,?,?,?)",
            (guild_id, user_id, author_id, content, int(time.time())),
        )

    async def list_notes(self, guild_id: int, user_id: int) -> list[tuple]:
        return await self.fetch_all(
            "SELECT id, author_id, content, created_at FROM notes "
            "WHERE guild_id=? AND user_id=? ORDER BY id ASC",
            (guild_id, user_id),
        )

    async def remove_note(self, guild_id: int, note_id: int) -> bool:
        async with self.conn.execute(
            "DELETE FROM notes WHERE guild_id=? AND id=?",
            (guild_id, note_id),
        ) as cur:
            await self.conn.commit()
            return cur.rowcount > 0

    async def note_count(self, guild_id: int, user_id: int) -> int:
        row = await self.fetch_one(
            "SELECT COUNT(*) FROM notes WHERE guild_id=? AND user_id=?",
            (guild_id, user_id),
        )
        return int(row[0]) if row else 0

    async def mod_action_count(self, guild_id: int, user_id: int) -> int:
        row = await self.fetch_one(
            "SELECT COUNT(*) FROM mod_actions WHERE guild_id=? AND target_id=?",
            (guild_id, user_id),
        )
        return int(row[0]) if row else 0

    async def list_mod_actions(self, guild_id: int, user_id: int, limit: int = 25) -> list[tuple]:
        return await self.fetch_all(
            "SELECT id, action, moderator_id, reason, created_at "
            "FROM mod_actions WHERE guild_id=? AND target_id=? "
            "ORDER BY id DESC LIMIT ?",
            (guild_id, user_id, limit),
        )


async def init(path: str) -> Database:
    conn = await aiosqlite.connect(path)
    await conn.execute("PRAGMA journal_mode=WAL")
    await conn.execute("PRAGMA foreign_keys=ON")
    await conn.executescript(SCHEMA)
    await conn.commit()
    log.info("Database ready at %s", path)
    return Database(conn)
