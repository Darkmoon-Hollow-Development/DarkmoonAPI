import os
import random
import re
from datetime import timedelta
from typing import Optional

import discord


EMBER_ORANGE = 0xFF6A1F
RULES_CHANNEL_ID = os.environ.get("RULES_CHANNEL_ID") or None

_DURATION_RE = re.compile(r"(?P<num>\d+)\s*(?P<unit>[wdhms])", re.IGNORECASE)
_MESSAGE_LINK_RE = re.compile(
    r"https?://(?:\w+\.)?discord(?:app)?\.com/channels/"
    r"(?P<guild>\d+)/(?P<channel>\d+)/(?P<message>\d+)"
)


def ember_embed(title: Optional[str] = None, description: Optional[str] = None) -> discord.Embed:
    return discord.Embed(title=title, description=description, color=EMBER_ORANGE)


async def safe_dm(user: discord.abc.User, embed: discord.Embed) -> None:
    try:
        await user.send(embed=embed)
    except (discord.Forbidden, discord.HTTPException, discord.NotFound, AttributeError):
        pass


def parse_duration(text: str) -> Optional[int]:
    if not text:
        return None
    total = 0
    matched = False
    for m in _DURATION_RE.finditer(text):
        matched = True
        n = int(m.group("num"))
        unit = m.group("unit").lower()
        if unit == "w":
            total += n * 7 * 86400
        elif unit == "d":
            total += n * 86400
        elif unit == "h":
            total += n * 3600
        elif unit == "m":
            total += n * 60
        elif unit == "s":
            total += n
    if not matched:
        try:
            return int(text)
        except ValueError:
            return None
    return total


def format_duration(seconds: int) -> str:
    if seconds <= 0:
        return "0s"
    w, rem = divmod(seconds, 7 * 86400)
    d, rem = divmod(rem, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if w:
        parts.append(f"{w}w")
    if d:
        parts.append(f"{d}d")
    if h:
        parts.append(f"{h}h")
    if m:
        parts.append(f"{m}m")
    if s:
        parts.append(f"{s}s")
    return " ".join(parts) if parts else "0s"


def parse_message_link(url: str) -> Optional[tuple[int, int, int]]:
    m = _MESSAGE_LINK_RE.search(url or "")
    if not m:
        return None
    return int(m.group("guild")), int(m.group("channel")), int(m.group("message"))


def truncate(text: Optional[str], limit: int = 1024) -> str:
    if not text:
        return "(empty)"
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


async def find_audit_entry(
    guild: discord.Guild,
    action: discord.AuditLogAction,
    target_id: int,
    within_secs: int = 5,
) -> Optional[discord.AuditLogEntry]:
    cutoff = discord.utils.utcnow() - timedelta(seconds=within_secs)
    try:
        async for entry in guild.audit_logs(limit=10, action=action):
            if entry.created_at < cutoff:
                continue
            target = entry.target
            target_oid = getattr(target, "id", None)
            if target_oid == target_id:
                return entry
    except (discord.Forbidden, discord.HTTPException):
        return None
    return None


def _expand_random(text: str) -> str:
    """Resolve {random: a ~ b ~ c} blocks, picking one choice. Brace-balanced."""
    out = text
    while True:
        idx = out.find("{random:")
        if idx < 0:
            break
        depth = 1
        i = idx + len("{random:")
        end = -1
        while i < len(out):
            ch = out[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i
                    break
            i += 1
        if end < 0:
            break
        inner = out[idx + len("{random:"):end]
        choices = [c.strip() for c in inner.split("~")]
        choices = [c for c in choices if c]
        chosen = random.choice(choices) if choices else ""
        out = out[:idx] + chosen + out[end + 1:]
    return out


def render_template(text: str, member: discord.abc.User, guild: Optional[discord.Guild] = None) -> str:
    """Substitute template placeholders. Supports Carl-bot style {user(...)} / {server(...)} / {random:...}.

    Placeholders:
      {user}              -> mention <@id>
      {user(id)}          -> str(id)
      {user(name)}        -> account name
      {user(displayname)} -> nickname or name
      {user(icon)}        -> avatar URL
      {server}            -> guild name
      {server(id)}        -> guild ID
      {server(icon)}      -> guild icon URL ("" if none)
      {server(members)}   -> member count
      {rules}             -> rules channel mention (back-compat)
      {member_count}      -> member count (back-compat)
      {username}          -> displayname (back-compat)
      {random: a ~ b ~ c} -> pick one
    """
    if not text:
        return ""
    text = _expand_random(text)

    g = guild or getattr(member, "guild", None)
    server_name = g.name if g else "the server"
    server_id = str(g.id) if g else ""
    server_icon = (g.icon.url if (g and g.icon) else "") or ""
    member_count = str(getattr(g, "member_count", 0) or 0) if g else "0"
    rules = f"<#{RULES_CHANNEL_ID}>" if RULES_CHANNEL_ID else "the rules channel"

    user_id = str(getattr(member, "id", ""))
    user_name = getattr(member, "name", "")
    user_displayname = getattr(member, "display_name", None) or user_name
    user_icon = ""
    avatar = getattr(member, "display_avatar", None) or getattr(member, "avatar", None)
    if avatar is not None:
        user_icon = getattr(avatar, "url", "") or ""
    mention = getattr(member, "mention", user_displayname)

    replacements = {
        "{user(id)}": user_id,
        "{user(name)}": user_name,
        "{user(displayname)}": user_displayname,
        "{user(icon)}": user_icon,
        "{user}": mention,
        "{server(id)}": server_id,
        "{server(icon)}": server_icon,
        "{server(members)}": member_count,
        "{server}": server_name,
        "{rules}": rules,
        "{member_count}": member_count,
        "{username}": user_displayname,
    }
    # Replace longer keys first so {user(id)} matches before {user}.
    for key in sorted(replacements.keys(), key=len, reverse=True):
        text = text.replace(key, replacements[key])
    return text


def emoji_key(emoji) -> str:
    """Stable string form of an emoji for storage and lookup."""
    if isinstance(emoji, str):
        return emoji.strip()
    # discord.PartialEmoji / Emoji
    name = getattr(emoji, "name", None)
    eid = getattr(emoji, "id", None)
    animated = getattr(emoji, "animated", False)
    if eid:
        prefix = "a" if animated else ""
        return f"<{prefix}:{name}:{eid}>"
    return name or ""
