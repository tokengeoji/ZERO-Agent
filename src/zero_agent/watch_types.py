"""Contracts shared by the scheduled collector and its read-only adapters."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

import httpx


@dataclass(frozen=True)
class Post:
    external_id: str
    url: str
    title: str
    text: str = ""
    published_at: datetime | None = None


@dataclass(frozen=True)
class Feed:
    key: str
    gather: Callable[[httpx.AsyncClient], Awaitable[list[Post]]] | None = None
    gather_with_cursor: Callable[
        [httpx.AsyncClient, str | None], Awaitable[tuple[list[Post], str | None]]
    ] | None = None

    def __post_init__(self) -> None:
        if (self.gather is None) == (self.gather_with_cursor is None):
            raise ValueError("A feed must define exactly one fetch method")
