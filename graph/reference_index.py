"""Narrow the records to check for references, in either arrival order.

Incoming record -> remove previous index entries -> update both lookups
    |
    |-- words in its text -> existing names it might mention
    +-- longest name term -> earlier texts that might mention it
                                  |
                         combine candidate IDs
                                  v
                   WorkplaceGraph checks exact boundaries
"""

import re
from collections import defaultdict


def _words(text: str) -> set[str]:
    # Preserve issue keys as one term. Also index individual words for page titles.
    return set(re.findall(r"\w+(?:-\w+)*", text.casefold())) | set(
        re.findall(r"\w+", text.casefold())
    )


class ReferenceIndex:
    """An exact reference must contain the longest word of the referenced name."""

    def __init__(self):
        self._names = defaultdict(set)
        self._mentions = defaultdict(set)
        self._known = {}

    def update(self, record: dict) -> set[str]:
        key = record["id"]
        old_anchor, old_words = self._known.get(key, ("", set()))
        self._names[old_anchor].discard(key)
        for word in old_words:
            self._mentions[word].discard(key)

        name = record["name"].casefold()
        anchor = max(_words(name), key=lambda word: (len(word), word), default="")
        words = _words(record["title"] + "\n" + record["text"])
        # Punctuation-only names have no anchor. Check those explicitly.
        if name:
            self._names[anchor].add(key)
        for word in words:
            self._mentions[word].add(key)
        self._known[key] = anchor, words

        candidates = self._names[""].copy()
        for word in words:
            candidates.update(self._names.get(word, ()))
        if name:
            candidates.update(self._mentions[anchor] if anchor else self._known)
        candidates.discard(key)
        return candidates
