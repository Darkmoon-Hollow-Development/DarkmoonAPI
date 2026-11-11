"""In-memory cache of the last deleted message per channel + /snipe command."""

import logging
import time

import discord
from discord import app_commands

from .helpers import ember_embed

log = logging.getLogger("emberbot.snipe")

SNIPE_TTL_SECS = 30 * 60  # 30 minutes

_SNIPE_CACHE: dict[int, dict] = {}


def register(bot) -> None:

    async def on_message_delete_snipe(message: discord.Message) -> None:
        if not message.guild or message.author.bot:
            return
        if not message.content and not message.attachments:
            return
        _SNIPE_CACHE[message.channel.id] = {
            "author_id": message.author.id,
            "author_name": str(message.author),
            "author_avatar": message.author.display_avatar.url,
            "content": message.content or "",
            "attachments": [a.url for a in message.attachments],
            "deleted_at": int(time.time()),
            "message_id": message.id,
        }

    bot.add_listener(on_message_delete_snipe, "on_message_delete")

    @bot.tree.command(description="Show the last deleted message in this channel (mod-only).")
    @app_commands.default_permissions(manage_messages=True)
    async def snipe(interaction: discord.Interaction) -> None:
        if not isinstance(interaction.channel, (discord.TextChannel, discord.Thread)):
            await interaction.response.send_message(
                "Use this in a text channel.", ephemeral=True
            )
            return
        info = _SNIPE_CACHE.get(interaction.channel.id)
        now = int(time.time())
        if not info or (now - info["deleted_at"]) > SNIPE_TTL_SECS:
            await interaction.response.send_message(
                "Nothing to snipe in this channel.", ephemeral=True
            )
            return
        embed = ember_embed(title="Last Deleted Message")
        embed.set_author(name=info["author_name"], icon_url=info["author_avatar"])
        if info["content"]:
            embed.description = info["content"][:4000]
        if info["attachments"]:
            embed.add_field(
                name=f"Attachments ({len(info['attachments'])})",
                value="\n".join(info["attachments"][:5]),
                inline=False,
            )
        elapsed = now - info["deleted_at"]
        embed.set_footer(
            text=f"By {info['author_name']} ({info['author_id']}) — deleted {elapsed}s ago"
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)
