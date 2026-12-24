"""Reading pages the way a person does: the words, without the code around them."""

import re
from html import unescape


def words(html) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split())


def main_words(answer) -> str:
    """What a page says between its menu and its footer."""
    return words(re.search(r"<main.*?</main>", answer.content.decode(), re.S)[0])
