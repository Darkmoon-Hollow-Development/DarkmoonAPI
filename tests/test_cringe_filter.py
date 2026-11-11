"""Tests for the configurable cringe-word message filter."""

import asyncio
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from emberbot.cringe_filter import find_blocked_phrase, load_words, moderate_message
except ModuleNotFoundError:
    find_blocked_phrase = load_words = moderate_message = None


def _require_feature():
    assert find_blocked_phrase is not None, "cringe filter is not implemented"


def test_words_load_from_editable_file():
    _require_feature()
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "words.txt"
        path.write_text("# blocked phrases\nVro\n\ngyatt\nfanum tax\n", encoding="utf-8")
        assert load_words(path) == ("vro", "gyatt", "fanum tax")


def test_matching_is_case_insensitive_and_phrase_aware():
    _require_feature()
    words = ("vro", "gyatt", "fanum tax")
    assert find_blocked_phrase("VRO, that was wild", words) == "vro"
    assert find_blocked_phrase("pay the Fanum   Tax", words) == "fanum tax"
    assert find_blocked_phrase("a gyatt!", words) == "gyatt"


def test_emoticons_are_allowed():
    _require_feature()
    variants = (
        "owo", "uwu", ">w<", ">w>", "qnq", "QwQ", "TwT",
        "○w○", "uωu", "UmU", ":3", "hellowoworld", "prefixuwusuffix",
    )
    for variant in variants:
        assert find_blocked_phrase(variant, ("vro", "gyatt")) is None, variant


def test_matching_does_not_filter_substrings():
    _require_feature()
    words = ("vro", "gyatt")
    assert find_blocked_phrase("vrooom", words) is None
    assert find_blocked_phrase("bro", words) is None


class FakeAuthor:
    bot = False
    mention = "<@123>"


class FakeChannel:
    def __init__(self):
        self.sent = []

    async def send(self, content, **kwargs):
        self.sent.append((content, kwargs))


class FakeMessage:
    def __init__(self, content):
        self.content = content
        self.author = FakeAuthor()
        self.channel = FakeChannel()
        self.guild = object()
        self.webhook_id = None
        self.deleted = False

    async def delete(self):
        self.deleted = True


def test_matching_message_is_deleted_and_author_is_warned():
    _require_feature()
    message = FakeMessage("please stop saying vro")
    asyncio.run(moderate_message(message, ("vro", "gyatt")))
    assert message.deleted is True
    assert len(message.channel.sent) == 1
    warning, options = message.channel.sent[0]
    assert warning.startswith("<@123>")
    assert "vro" in warning
    assert options == {"delete_after": 15}


def test_clean_message_is_untouched():
    _require_feature()
    message = FakeMessage("bro, nice build")
    asyncio.run(moderate_message(message, ("vro", "gyatt")))
    assert message.deleted is False
    assert message.channel.sent == []


def _run():
    funcs = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    failures = 0
    for function in funcs:
        try:
            function()
            print(f"PASS {function.__name__}")
        except AssertionError as error:
            failures += 1
            print(f"FAIL {function.__name__}: {error}")
        except Exception as error:
            failures += 1
            print(f"ERROR {function.__name__}: {type(error).__name__}: {error}")
    print(f"\n{len(funcs) - failures}/{len(funcs)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(_run())
