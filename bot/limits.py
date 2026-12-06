"""In-memory limits: per-user rate limit, file_id cache, failure streaks."""

from __future__ import annotations

import time
from collections import OrderedDict, defaultdict, deque


class RateLimiter:
    """Sliding window: at most `limit` hits per `window` seconds per key."""

    def __init__(self, limit: int, window: float = 60.0, clock=time.monotonic):
        self.limit = limit
        self.window = window
        self._clock = clock
        self._hits: dict[int, deque[float]] = defaultdict(deque)

    def allow(self, key: int) -> bool:
        if self.limit <= 0:
            return True
        now = self._clock()
        hits = self._hits[key]
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        return True


class FileIdCache:
    """{(platform, post_id): (caption, ((kind, telegram_file_id), ...), song or None)}, oldest entries dropped first."""

    def __init__(self, max_size: int = 500):
        self.max_size = max_size
        self._data: OrderedDict[tuple[str, str], tuple] = OrderedDict()

    def get(self, key: tuple[str, str]) -> tuple | None:
        return self._data.get(key)

    def put(self, key: tuple[str, str], value: tuple) -> None:
        self._data[key] = value
        self._data.move_to_end(key)
        while len(self._data) > self.max_size:
            self._data.popitem(last=False)

    def discard(self, key: tuple[str, str]) -> None:
        self._data.pop(key, None)

    def __len__(self) -> int:
        return len(self._data)


class FailureStreak:
    """Counts consecutive extract_failed per platform; fires once every `threshold` in a row."""

    def __init__(self, threshold: int = 5):
        self.threshold = threshold
        self._counts: dict[str, int] = defaultdict(int)

    def success(self, platform: str) -> None:
        self._counts[platform] = 0

    def failure(self, platform: str) -> bool:
        self._counts[platform] += 1
        if self._counts[platform] >= self.threshold:
            self._counts[platform] = 0
            return True
        return False
