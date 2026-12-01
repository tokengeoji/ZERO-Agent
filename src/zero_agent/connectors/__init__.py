"""Real read-only source adapters. No live/demo fallback records."""

from .github import GithubBountyConnector
from .gov24 import Gov24Connector

__all__ = ["GithubBountyConnector", "Gov24Connector"]
