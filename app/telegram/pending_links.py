"""A character link waiting for the user's name.

A user who arrives from a character link and has not given a name yet is
asked for it first; the character's chat opens when they answer. Kept in
memory on purpose: it is a few minutes of UI state, not data. After a restart
(or when it expires) the user simply gets the character gallery after the
answer, which is what a plain /start does.
"""

import time

MAX_PENDING = 1000


class PendingLinks:
    def __init__(self, ttl: float = 3600.0, clock=time.monotonic):
        self.ttl = ttl
        self.clock = clock
        self._links: dict[object, tuple[str, float]] = {}

    def set(self, user_id, slug: str) -> None:
        now = self.clock()
        self._prune(now)
        self._links[user_id] = (slug, now)

    def pop(self, user_id) -> str | None:
        """The waiting character slug (once), or None."""
        entry = self._links.pop(user_id, None)
        if entry is None or self.clock() - entry[1] > self.ttl:
            return None
        return entry[0]

    def _prune(self, now: float) -> None:
        for key in [k for k, (_, created) in self._links.items() if now - created > self.ttl]:
            del self._links[key]
        while len(self._links) >= MAX_PENDING:
            del self._links[next(iter(self._links))]
