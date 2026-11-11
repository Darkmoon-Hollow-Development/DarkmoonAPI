"""Typed config getters/setters over the guild_config key-value table."""

from typing import Optional


LOG_CHANNEL_KEYS = {
    "message": "log_channel_message",
    "member": "log_channel_member",
    "mod": "log_channel_mod",
}

WELCOME_CHANNEL_KEY = "welcome_channel"


async def get_log_channel(db, guild_id: int, kind: str) -> Optional[int]:
    key = LOG_CHANNEL_KEYS.get(kind)
    if not key:
        return None
    val = await db.get_config(guild_id, key)
    return int(val) if val else None


async def set_log_channel(db, guild_id: int, kind: str, channel_id: Optional[int]) -> None:
    key = LOG_CHANNEL_KEYS.get(kind)
    if not key:
        return
    await db.set_config(guild_id, key, str(channel_id) if channel_id else None)


async def get_welcome_channel(db, guild_id: int) -> Optional[int]:
    val = await db.get_config(guild_id, WELCOME_CHANNEL_KEY)
    return int(val) if val else None


async def set_welcome_channel(db, guild_id: int, channel_id: Optional[int]) -> None:
    await db.set_config(guild_id, WELCOME_CHANNEL_KEY, str(channel_id) if channel_id else None)


MUTE_ROLE_KEY = "mute_role"


async def get_mute_role(db, guild_id: int) -> Optional[int]:
    val = await db.get_config(guild_id, MUTE_ROLE_KEY)
    return int(val) if val else None


async def set_mute_role(db, guild_id: int, role_id: Optional[int]) -> None:
    await db.set_config(guild_id, MUTE_ROLE_KEY, str(role_id) if role_id else None)
