"""GitHub API client for checking commit existence in official repos."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import requests


class GitHubClient:
    """Check whether commits exist in official Mattermost repositories/tags."""

    BASE = "https://api.github.com"

    # Official repos to check commits against
    OFFICIAL_REPOS = [
        "mattermost/mattermost",
        "mattermost/mattermost-server",
        "mattermost/desktop",
        "mattermost/mattermost-mobile",
    ]

    def __init__(self, token: str, cache_dir: str = ".cache") -> None:
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github.v3+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._cache_file = self.cache_dir / "commit_cache.json"
        self._cache: dict[str, bool | None] = self._load_cache()

    # -- cache ----------------------------------------------------------

    def _load_cache(self) -> dict[str, bool | None]:
        if self._cache_file.exists():
            try:
                return json.loads(self._cache_file.read_text())
            except (json.JSONDecodeError, OSError):
                pass
        return {}

    def _save_cache(self) -> None:
        self._cache_file.write_text(json.dumps(self._cache, indent=2))

    # -- helpers --------------------------------------------------------

    def _get(self, path: str) -> requests.Response:
        while True:
            resp = self.session.get(f"{self.BASE}{path}")
            if resp.status_code == 403:
                # Rate limit
                reset = int(resp.headers.get("X-RateLimit-Reset", "0"))
                wait = max(reset - int(time.time()), 1)
                if wait > 300:
                    wait = 60  # cap at 60s
                print(f"  ⏳ GitHub rate limit hit, waiting {wait}s …")
                time.sleep(wait)
                continue
            return resp

    # -- public ---------------------------------------------------------

    def commit_exists_in_official_repo(self, commit_sha: str) -> bool:
        """Check if a commit SHA exists in any official Mattermost repo."""
        if not commit_sha or len(commit_sha) < 7:
            return False

        cache_key = commit_sha[:12]
        if cache_key in self._cache:
            return bool(self._cache[cache_key])

        for repo in self.OFFICIAL_REPOS:
            resp = self._get(f"/repos/{repo}/commits/{commit_sha}")
            if resp.status_code == 200:
                self._cache[cache_key] = True
                self._save_cache()
                return True
            # 404 = not found, 422 = invalid sha — try next repo

        self._cache[cache_key] = False
        self._save_cache()
        return False

    def get_official_release_tags(self, repo: str = "mattermost/mattermost") -> list[str]:
        """Fetch release tag names from an official repo."""
        tags: list[str] = []
        resp = self._get(f"/repos/{repo}/tags?per_page=100")
        if resp.status_code == 200:
            tags = [t["name"] for t in resp.json()]
        return tags
