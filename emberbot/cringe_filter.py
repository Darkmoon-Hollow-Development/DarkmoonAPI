import logging
import re
from functools import lru_cache
from pathlib import Path


log = logging.getLogger("emberbot.cringe_filter")
WORDS_PATH = Path(__file__).with_name("cringe_words.txt")


def load_words(path: Path) -> tuple[str, ...]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return tuple(dict.fromkeys(
        line.strip().casefold()
        for line in lines
        if line.strip() and not line.lstrip().startswith("#")
    ))


@lru_cache(maxsize=None)
def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    parts = (re.escape(part) for part in phrase.split())
    return re.compile(rf"(?<!\w){r'\s+'.join(parts)}(?!\w)", re.IGNORECASE)


def find_blocked_phrase(content: str, words: tuple[str, ...]) -> str | None:
    return next((word for word in words if _phrase_pattern(word).search(content)), None)


async def moderate_message(message, words: tuple[str, ...]) -> None:
    if message.author.bot or message.webhook_id is not None or not message.guild:
        return
    phrase = find_blocked_phrase(message.content, words)
    if phrase is None:
        return
    await message.delete()
    await message.channel.send(
        f"{message.author.mention}, your message was removed. "
        f"Please use normal wording instead of `{phrase}`.",
        delete_after=15,
    )


def register(bot) -> None:
    import discord
    try:
        words = load_words(WORDS_PATH)
    except OSError:
        log.exception("Could not load blocked phrases from %s", WORDS_PATH)
        return
    if not words:
        log.warning("Cringe-word filter disabled because %s is empty", WORDS_PATH)
        return

    async def on_message_cringe_filter(message: discord.Message) -> None:
        try:
            await moderate_message(message, words)
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            log.warning("Could not moderate message %s", message.id)

    bot.add_listener(on_message_cringe_filter, "on_message")
    log.info("Cringe-word filter enabled with %d blocked phrases", len(words))
