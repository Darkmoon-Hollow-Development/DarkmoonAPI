"""/embed slash command — composer for posting a rich embed in any channel."""

import logging
from typing import Optional

import discord
from discord import app_commands

from .helpers import EMBER_ORANGE

log = logging.getLogger("emberbot.embed_cmd")


def _parse_color(value: Optional[str]) -> int:
    if not value:
        return EMBER_ORANGE
    v = value.strip().lstrip("#")
    try:
        return int(v, 16)
    except ValueError:
        return EMBER_ORANGE


def register(bot) -> None:

    @bot.tree.command(description="Compose and post a rich embed in any channel.")
    @app_commands.describe(
        channel="Channel to post the embed in",
        title="Embed title (optional)",
        description="Embed body. Use \\n for newlines.",
        color="Hex color (e.g. FF6A1F or #FF6A1F). Defaults to ember orange.",
        image="Image URL (large image at the bottom)",
        thumbnail="Thumbnail URL (small image, top right)",
        footer="Footer text (optional)",
    )
    @app_commands.default_permissions(manage_messages=True)
    async def embed(
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        title: Optional[str] = None,
        description: Optional[str] = None,
        color: Optional[str] = None,
        image: Optional[str] = None,
        thumbnail: Optional[str] = None,
        footer: Optional[str] = None,
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        if not (title or description or image or thumbnail or footer):
            await interaction.response.send_message(
                "Embed needs at least one of: title, description, image, thumbnail, footer.",
                ephemeral=True,
            )
            return
        e = discord.Embed(color=_parse_color(color))
        if title:
            e.title = title
        if description:
            e.description = description.replace("\\n", "\n")
        if image:
            e.set_image(url=image)
        if thumbnail:
            e.set_thumbnail(url=thumbnail)
        if footer:
            e.set_footer(text=footer)
        try:
            sent = await channel.send(embed=e)
        except discord.Forbidden:
            await interaction.response.send_message(
                f"I can't post in {channel.mention}.", ephemeral=True
            )
            return
        except discord.HTTPException as ex:
            await interaction.response.send_message(
                f"Send failed: `{ex}`", ephemeral=True
            )
            return
        await interaction.response.send_message(
            f"Posted: [jump]({sent.jump_url})", ephemeral=True
        )
