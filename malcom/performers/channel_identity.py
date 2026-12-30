"""Tell a performer's own YouTube channel from the channel of another act.

A name alone proves little: "LUCY" is a Japanese idol, a Japanese rock singer
and, as "LUCY ISLAND", a Korean band (issue #176).
"""

import re
import unicodedata

import jaconv

# Words that a channel title adds to the name, after _fold()
CHANNEL_WORDS = re.compile(
    r"(?<![a-z0-9])(?:official|youtube|channn?el|ch|topic|music|live|jp|japan|tokyo|tv)(?![a-z0-9])"
    r"|(?:official|channel|vevo|jp|tv)(?![a-z0-9])|公式|おふぃしゃる|ちゃんねる|音楽"
)
# Words that may follow the name in a video title without making it a longer name
TITLE_WORDS = (
    r"(?:official|music|video|mv|pv|live|lyric|full|digest|teaser|one-?man|free|tour|band|cover|at|in|on|feat|ft|vs|x|and|presents"
    r"|(?:1st|2nd|3rd|\d+th))(?![a-z0-9])"
)
SEPARATORS = re.compile(r"[()\[\]【】「」『』/|:~]|\s[-–—]\s|[-–—](?![a-z0-9])")
KANA = re.compile(r"[\u3041-\u3096\u30a1-\u30fa]")
JAPANESE_PLACES = re.compile(
    r"日本|東京|大阪|京都|名古屋|福岡|札幌|仙台|横浜|渋谷|新宿|下北沢|吉祥寺|初台"
    r"|\b(?:japan|japanese|tokyo|osaka|kyoto|nagoya|fukuoka|sapporo|sendai|yokohama|shibuya|shinjuku|shimokitazawa)\b",
    re.IGNORECASE,
)
# A shorter Japanese name is too often a common word or a given name
MIN_DISTINCT_NAME_LENGTH = 4


def _fold(text: str) -> str:
    """Return the text without differences in width, case and kana."""
    return jaconv.kata2hira(unicodedata.normalize("NFKC", text)).lower()


def _key(text: str) -> str:
    """Return the letters and digits of folded text, without the words that channels add."""
    return re.sub(r"[\W_]", "", CHANNEL_WORDS.sub(" ", text)) or re.sub(r"[\W_]", "", text)


def _name_pattern(name: str) -> str | None:
    """Return a pattern for the folded name as a whole word, or None for a name without letters."""
    characters = [re.escape(character) for character in _fold(name) if character.isalnum()]
    if not characters:
        return None
    pattern = r"[\W_]*".join(characters)
    return rf"(?<![a-z0-9]){pattern}(?![a-z0-9])" if name.isascii() else pattern


def is_performer_channel(name: str, channel_title: str) -> bool:
    """Tell whether the channel title is the performer's name.

    The title may add words such as "official", and the name in another
    script. A longer name is another act: "LUCY ISLAND" is not "LUCY".
    """
    name, title = _fold(name), _fold(channel_title)
    key = _key(name)
    if not key or not _key(title):
        return False
    if key in {_key(title), *(_key(part) for part in SEPARATORS.split(title))}:
        return True

    words = title.split()
    for split in range(1, len(words)):
        for candidate, rest in ((words[:split], words[split:]), (words[split:], words[:split])):
            if _key(" ".join(candidate)) != key:
                continue
            other_script = bool(re.search(r"[a-z]", key)) != bool(re.search(r"[a-z]", " ".join(rest)))
            if other_script or (not key.isascii() and len(key) >= MIN_DISTINCT_NAME_LENGTH):
                return True
    return False


def find_own_channel(name: str, videos: list[dict]) -> tuple[str | None, list[str]]:
    """Return the ID of the performer's channel in the search results.

    When the results show more than one act with the name, the ID is None and
    the list has the titles of their channels.
    """
    pattern = _name_pattern(name)
    titles = {video["channel_id"]: video["channel_name"] for video in videos if video.get("channel_id")}
    own = {channel_id: title for channel_id, title in titles.items() if is_performer_channel(name, title)}
    # YouTube makes a "Topic" channel beside the channel of the act itself
    generated = {channel_id for channel_id, title in own.items() if re.search(r"- topic$|vevo$", title, re.IGNORECASE)}
    own_ids = [channel_id for channel_id in own if channel_id not in generated] or list(generated)[:1]
    others = [
        channel_id
        for channel_id, title in titles.items()
        if channel_id not in own and pattern and re.search(pattern, _fold(title))
    ]
    if len(own_ids) + len(others) > 1:
        return None, [titles[channel_id] for channel_id in own_ids + others]
    return (own_ids[0] if own_ids else None), []


def title_names_performer(name: str, title: str) -> bool:
    """Tell whether a video title starts with the performer's name, and not with a longer name."""
    pattern = _name_pattern(name)
    match = pattern and re.match(rf"[\W_]*{pattern}", _fold(title))
    if not match:
        return False
    rest = _fold(title)[match.end() :]
    return not (name.isascii() and re.match(rf"\s+(?!{TITLE_WORDS})[a-z]", rest))


def shows_japan(country: str, *texts: str) -> bool:
    """Tell whether the channel's country, or without one its texts, point to Japan."""
    if country:
        return country == "JP"
    return any(KANA.search(text) or JAPANESE_PLACES.search(text) for text in texts)
