"""/close and /reopen for support forum posts: tag and archive a post, or undo it."""

import logging
import os
from typing import Optional

import discord
from discord import app_commands

from .helpers import ember_embed
from .support_autoreply import SUPPORT_CHANNEL_ID

log = logging.getLogger("emberbot.support_close")

CLOSE_REASONS = {
    "finished": ("Post Closed: Finished", "This post has been resolved and is now closed.", int(os.environ.get("SUPPORT_FINISHED_TAG_ID") or 0)),
    "no_action": ("Post Closed: No Action", "This post was closed with no action taken.", int(os.environ.get("SUPPORT_NO_ACTION_TAG_ID") or 0)),
}
CLOSE_TAG_IDS = {tag_id for _, _, tag_id in CLOSE_REASONS.values()}
MAX_POST_TAGS = 5


async def _support_post_or_reject(interaction: discord.Interaction, action: str) -> Optional[discord.Thread]:
    thread = interaction.channel
    if not isinstance(thread, discord.Thread) or thread.parent_id != SUPPORT_CHANNEL_ID:
        await interaction.response.send_message(
            f"Use this inside a post in <#{SUPPORT_CHANNEL_ID}>.", ephemeral=True
        )
        return None
    perms = interaction.permissions
    if interaction.user.id != thread.owner_id and not (perms.manage_messages or perms.manage_threads):
        await interaction.response.send_message(
            f"Only the post's author or a moderator can {action} it.", ephemeral=True
        )
        return None
    return thread


def register(bot) -> None:
    if not SUPPORT_CHANNEL_ID:
        log.info("SUPPORT_CHANNEL_ID not set; /close and /reopen disabled.")
        return

    @bot.tree.command(description="Close this support post as finished or no action.")
    @app_commands.describe(reason="Why the post is being closed")
    @app_commands.choices(reason=[
        app_commands.Choice(name="Finished", value="finished"),
        app_commands.Choice(name="No action", value="no_action"),
    ])
    async def close(interaction: discord.Interaction, reason: app_commands.Choice[str]) -> None:
        thread = await _support_post_or_reject(interaction, "close")
        if thread is None:
            return

        title, description, tag_id = CLOSE_REASONS[reason.value]
        embed = ember_embed(
            title=title,
            description=f"{description}\n\nThe author or a moderator can run `/reopen` in this post to open it again.",
        )
        embed.set_footer(text=f"Closed by {interaction.user.display_name}")
        await interaction.response.send_message(embed=embed)

        tags = [t for t in thread.applied_tags if t.id not in CLOSE_TAG_IDS]
        close_tag = thread.parent.get_tag(tag_id) if isinstance(thread.parent, discord.ForumChannel) else None
        if close_tag is not None:
            tags = tags[: MAX_POST_TAGS - 1] + [close_tag]
        else:
            log.warning("Close tag %s not found on forum %s", tag_id, SUPPORT_CHANNEL_ID)
        # Archive after the reply, since posting in an archived thread reopens it.
        try:
            await thread.edit(
                applied_tags=tags,
                archived=True,
                reason=f"Closed ({reason.name}) by {interaction.user}",
            )
        except discord.HTTPException:
            log.exception("Failed to archive support post %s", thread.id)
            await interaction.followup.send(
                "Posted the close message, but I couldn't tag and archive the post. "
                "Check that I have Manage Threads in the support forum.",
                ephemeral=True,
            )

    @bot.tree.command(description="Reopen this support post and remove its closed tag.")
    async def reopen(interaction: discord.Interaction) -> None:
        thread = await _support_post_or_reject(interaction, "reopen")
        if thread is None:
            return

        tags = [t for t in thread.applied_tags if t.id not in CLOSE_TAG_IDS]
        if not thread.archived and len(tags) == len(thread.applied_tags):
            await interaction.response.send_message("This post isn't closed.", ephemeral=True)
            return
        try:
            await thread.edit(
                applied_tags=tags,
                archived=False,
                reason=f"Reopened by {interaction.user}",
            )
        except discord.HTTPException:
            log.exception("Failed to reopen support post %s", thread.id)
            await interaction.response.send_message(
                "I couldn't reopen the post. Check that I have Manage Threads in the support forum.",
                ephemeral=True,
            )
            return

        embed = ember_embed(title="Post Reopened", description="This post is open again.")
        embed.set_footer(text=f"Reopened by {interaction.user.display_name}")
        await interaction.response.send_message(embed=embed)
