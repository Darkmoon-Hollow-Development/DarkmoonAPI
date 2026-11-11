"""Auto-role on join.

Every member is granted JOIN_ROLE_ID on join, no matter what.
"""

import logging
import os

import discord

log = logging.getLogger("emberbot.autorole")

JOIN_ROLE_ID = int(os.environ.get("JOIN_ROLE_ID") or 0)


async def _grant_role(member: discord.Member, *, reason: str) -> None:
    role = member.guild.get_role(JOIN_ROLE_ID)
    if role is None:
        log.warning("Join role %s not found in guild %s", JOIN_ROLE_ID, member.guild.id)
        return
    if role in member.roles:
        return
    try:
        await member.add_roles(role, reason=reason)
        log.info("Granted role %s to %s (%s)", JOIN_ROLE_ID, member, member.id)
    except discord.Forbidden:
        log.warning("Missing permission to grant role %s to %s", JOIN_ROLE_ID, member.id)
    except discord.HTTPException as e:
        log.warning("Failed to grant role %s to %s: %s", JOIN_ROLE_ID, member.id, e)


def register(bot) -> None:
    if not JOIN_ROLE_ID:
        log.info("Auto-role disabled (JOIN_ROLE_ID not set)")
        return

    async def on_member_join(member: discord.Member) -> None:
        if member.bot:
            return
        await _grant_role(member, reason="Auto-role on join")

    bot.add_listener(on_member_join, "on_member_join")
    log.info("Auto-role registered (role=%s)", JOIN_ROLE_ID)
