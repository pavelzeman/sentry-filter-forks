"""Sentry API client with rate limiting."""

from __future__ import annotations

import time
from typing import Any

import requests


class SentryClient:
    """Thin wrapper around the Sentry REST API with automatic rate-limit handling."""

    BASE = "https://us.sentry.io/api/0"

    def __init__(self, token: str, org: str) -> None:
        self.org = org
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        })

    # -- helpers --------------------------------------------------------

    def _request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        url = f"{self.BASE}{path}"
        while True:
            resp = self.session.request(method, url, **kwargs)
            if resp.status_code == 429:
                retry_after = int(resp.headers.get("Retry-After", "5"))
                print(f"  ⏳ Sentry rate limit hit, waiting {retry_after}s …")
                time.sleep(retry_after)
                continue
            resp.raise_for_status()
            return resp

    def _get(self, path: str, **kwargs: Any) -> Any:
        return self._request("GET", path, **kwargs).json()

    def _put(self, path: str, **kwargs: Any) -> Any:
        return self._request("PUT", path, **kwargs).json()

    # -- public API -----------------------------------------------------

    def list_project_issues(
        self, project: str, *, query: str = "is:unresolved", cursor: str | None = None
    ) -> tuple[list[dict], str | None]:
        """Return (issues, next_cursor) for a project."""
        params: dict[str, Any] = {"query": query}
        if cursor:
            params["cursor"] = cursor
        resp = self._request(
            "GET",
            f"/projects/{self.org}/{project}/issues/",
            params=params,
        )
        # Parse Link header for pagination
        next_cursor = None
        link = resp.headers.get("Link", "")
        for part in link.split(","):
            if 'rel="next"' in part and 'results="true"' in part:
                # extract cursor param
                import re
                m = re.search(r'cursor=([^&>]+)', part)
                if m:
                    next_cursor = m.group(1)
        return resp.json(), next_cursor

    def get_all_project_issues(self, project: str, *, query: str = "is:unresolved") -> list[dict]:
        """Paginate through all issues for a project."""
        all_issues: list[dict] = []
        cursor = None
        while True:
            issues, cursor = self.list_project_issues(project, query=query, cursor=cursor)
            all_issues.extend(issues)
            if not cursor:
                break
        return all_issues

    def get_issue_events(self, issue_id: str, *, limit: int = 50) -> list[dict]:
        """Fetch recent events for an issue."""
        return self._get(
            f"/organizations/{self.org}/issues/{issue_id}/events/",
            params={"limit": limit},
        )

    def get_issue_tags(self, issue_id: str, tag_key: str) -> list[dict]:
        """Fetch tag value distribution for an issue."""
        try:
            return self._get(
                f"/organizations/{self.org}/issues/{issue_id}/tags/{tag_key}/values/",
            )
        except requests.HTTPError:
            return []

    def update_issue(self, issue_id: str, data: dict) -> dict:
        """Update an issue (status, assignedTo, etc.)."""
        return self._put(
            f"/organizations/{self.org}/issues/{issue_id}/",
            json=data,
        )

    def tag_as_fork(self, issue_id: str) -> None:
        """Mark an issue as fork-originated by ignoring it."""
        # Sentry doesn't support arbitrary custom tags via the issue update API,
        # so we ignore the issue instead.  The issue title in the report serves
        # as the record of the fork classification.
        self.update_issue(issue_id, {"status": "ignored"})
