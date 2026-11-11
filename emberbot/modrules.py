"""Moderation rules that need no discord.py: role hierarchy checks and the mute deny set.

Objects passed to can_moderate are duck-typed on .id, .top_role, .guild.owner_id and .bot
so the rules can be tested without a Discord connection.
"""

from typing import Optional

MUTE_DENY = (
    "send_messages",
    "send_messages_in_threads",
    "create_public_threads",
    "create_private_threads",
    "add_reactions",
    "speak",
)


def can_moderate(actor, target, me) -> Optional[str]:
    """Return a refusal message when actor (or the bot) may not act on target, else None."""
    if target.id == actor.id:
        return "You can't do that to yourself."
    if target.id == me.id:
        return "You can't do that to me."
    owner_id = target.guild.owner_id
    if target.id == owner_id:
        return "You can't do that to the server owner."
    if actor.id != owner_id and target.top_role >= actor.top_role:
        return "That member's top role is at or above yours."
    if target.top_role >= me.top_role:
        return "That member's top role is at or above mine."
    return None
