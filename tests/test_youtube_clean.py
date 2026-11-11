"""Tests for the pure YouTube tracker-stripping logic.

Runnable without discord.py / pytest:  python3 tests/test_youtube_clean.py
Also works under pytest if installed.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from emberbot.youtube_clean import clean_youtube_urls


def test_youtu_be_share_link_keeps_timestamp():
    text = "https://youtu.be/oFx46sqo8O0?si=98rBr9_5V6rCmkNd&t=42"
    new, changed = clean_youtube_urls(text)
    assert changed is True
    assert new == "https://www.youtube.com/watch?v=oFx46sqo8O0&t=42"


def test_youtu_be_share_link_no_timestamp():
    text = "https://youtu.be/oFx46sqo8O0?si=98rBr9_5V6rCmkNd"
    new, changed = clean_youtube_urls(text)
    assert changed is True
    assert new == "https://www.youtube.com/watch?v=oFx46sqo8O0"


def test_watch_url_strips_tracker_keeps_v_and_t():
    text = "https://www.youtube.com/watch?v=oFx46sqo8O0&si=ABC&pp=xyz&t=90"
    new, changed = clean_youtube_urls(text)
    assert changed is True
    assert new == "https://www.youtube.com/watch?v=oFx46sqo8O0&t=90"


def test_shorts_with_tracker_normalized_to_watch():
    text = "https://youtube.com/shorts/oFx46sqo8O0?si=ABC"
    new, changed = clean_youtube_urls(text)
    assert changed is True
    assert new == "https://www.youtube.com/watch?v=oFx46sqo8O0"


def test_live_with_tracker_normalized_to_watch():
    text = "https://www.youtube.com/live/oFx46sqo8O0?si=ABC&t=10"
    new, changed = clean_youtube_urls(text)
    assert changed is True
    assert new == "https://www.youtube.com/watch?v=oFx46sqo8O0&t=10"


def test_clean_watch_link_is_left_untouched():
    text = "https://www.youtube.com/watch?v=oFx46sqo8O0&t=42"
    new, changed = clean_youtube_urls(text)
    assert changed is False
    assert new == text


def test_bare_youtu_be_without_tracker_left_untouched():
    text = "https://youtu.be/oFx46sqo8O0"
    new, changed = clean_youtube_urls(text)
    assert changed is False
    assert new == text


def test_playlist_param_is_preserved():
    text = "https://www.youtube.com/watch?v=oFx46sqo8O0&list=PL123&index=2&si=ABC"
    new, changed = clean_youtube_urls(text)
    assert changed is True
    assert new == "https://www.youtube.com/watch?v=oFx46sqo8O0&list=PL123&index=2"


def test_non_youtube_url_untouched():
    text = "https://example.com/watch?v=oFx46sqo8O0&si=ABC"
    new, changed = clean_youtube_urls(text)
    assert changed is False
    assert new == text


def test_text_around_link_is_preserved():
    text = "check this out https://youtu.be/oFx46sqo8O0?si=ABC it's great"
    new, changed = clean_youtube_urls(text)
    assert changed is True
    assert new == "check this out https://www.youtube.com/watch?v=oFx46sqo8O0 it's great"


def test_multiple_links_both_cleaned():
    text = (
        "https://youtu.be/aaaaaaaaaaa?si=1 and "
        "https://www.youtube.com/watch?v=bbbbbbbbbbb&si=2"
    )
    new, changed = clean_youtube_urls(text)
    assert changed is True
    assert new == (
        "https://www.youtube.com/watch?v=aaaaaaaaaaa and "
        "https://www.youtube.com/watch?v=bbbbbbbbbbb"
    )


def test_inline_code_is_not_touched():
    text = "look at `https://youtu.be/oFx46sqo8O0?si=ABC`"
    new, changed = clean_youtube_urls(text)
    assert changed is False
    assert new == text


def test_fenced_code_block_is_not_touched():
    text = "```\nhttps://youtu.be/oFx46sqo8O0?si=ABC\n```"
    new, changed = clean_youtube_urls(text)
    assert changed is False
    assert new == text


def test_m_and_music_hosts_handled():
    text = "https://m.youtube.com/watch?v=oFx46sqo8O0&si=ABC"
    new, changed = clean_youtube_urls(text)
    assert changed is True
    assert new == "https://www.youtube.com/watch?v=oFx46sqo8O0"


def test_http_scheme_preserved_as_https_canonical():
    # A tracker link without scheme-less host still normalizes to https canonical.
    text = "http://youtu.be/oFx46sqo8O0?si=ABC"
    new, changed = clean_youtube_urls(text)
    assert changed is True
    assert new == "https://www.youtube.com/watch?v=oFx46sqo8O0"


def _run():
    funcs = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failures = 0
    for fn in funcs:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"FAIL {fn.__name__}: {e}")
        except Exception as e:  # noqa: BLE001
            failures += 1
            print(f"ERROR {fn.__name__}: {type(e).__name__}: {e}")
    print(f"\n{len(funcs) - failures}/{len(funcs)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(_run())
