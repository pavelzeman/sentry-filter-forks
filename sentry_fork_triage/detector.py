"""Fork detection heuristics."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from sentry_fork_triage.github_client import GitHubClient

# Semver pattern for official Mattermost releases: v9.11.0, 9.11.0, v10.0.1-rc1, etc.
OFFICIAL_VERSION_RE = re.compile(
    r"^v?\d+\.\d+\.\d+(-rc\d+)?(-\d+)?$"
)

# SHA pattern (at least 7 hex chars)
SHA_RE = re.compile(r"\b([0-9a-f]{7,40})\b")

# Known official/customer domains (substrings — if any matches, domain is "known")
KNOWN_DOMAINS = {
    "mattermost.com",
    "cloud.mattermost.com",
    "community.mattermost.com",
    "localhost",
    "127.0.0.1",
}


@dataclass
class DetectionResult:
    """Result of fork detection analysis for a single issue."""

    issue_id: str
    title: str
    project: str
    is_fork: bool = False
    confidence: float = 0.0
    trigger: str = ""
    details: dict[str, Any] = field(default_factory=dict)


def _extract_sha_from_release(release: str) -> str | None:
    """Try to extract a commit SHA from a Sentry release string."""
    if not release:
        return None
    # Common patterns: "abc123def456", "mattermost-server@abc123def456",
    # "v9.11.0+abc123def456", "some-prefix-abc123def456"
    # Try the whole string first if it looks like a SHA
    if re.fullmatch(r"[0-9a-f]{7,40}", release):
        return release
    # Look for SHA in the string
    m = SHA_RE.search(release)
    if m:
        candidate = m.group(1)
        # Avoid matching version numbers that look like hex
        if len(candidate) >= 7:
            return candidate
    return None


def _extract_version_from_release(release: str) -> str | None:
    """Extract a version string from a Sentry release."""
    if not release:
        return None
    # Try to find semver-like pattern
    m = re.search(r"v?\d+\.\d+\.\d+[^\s]*", release)
    if m:
        return m.group(0)
    return release  # return as-is for pattern matching


def _is_known_domain(domain: str) -> bool:
    """Check if a domain is a known official/customer domain."""
    domain = domain.lower().strip()
    return any(known in domain for known in KNOWN_DOMAINS)


def analyze_issue(
    issue: dict,
    events: list[dict],
    url_tag_values: list[dict],
    github: GitHubClient,
    verbose: bool = False,
) -> DetectionResult:
    """Analyze a single Sentry issue for fork indicators."""
    issue_id = str(issue["id"])
    title = issue.get("title", "(no title)")
    project = issue.get("project", {}).get("slug", "unknown")
    result = DetectionResult(issue_id=issue_id, title=title, project=project)

    # -- 1. Release hash check ------------------------------------------
    releases: set[str] = set()
    for event in events:
        rel = event.get("release")
        if rel:
            releases.add(rel)
    # Also check the issue-level release
    issue_release = issue.get("metadata", {}).get("release") or ""
    if issue_release:
        releases.add(issue_release)

    sha_checked = False
    sha_found_official = False
    for rel in releases:
        sha = _extract_sha_from_release(rel)
        if sha:
            sha_checked = True
            if github.commit_exists_in_official_repo(sha):
                sha_found_official = True
                result.details["release_sha_official"] = sha
                break
            else:
                result.details["release_sha_unknown"] = sha

    if sha_checked and not sha_found_official:
        result.is_fork = True
        result.confidence = 0.9
        result.trigger = "release_hash"
        if verbose:
            print(f"  → Release SHA not in official repos: {result.details.get('release_sha_unknown', 'N/A')} ⚠️")

    # -- 2. Domain clustering -------------------------------------------
    domains: list[str] = []
    for tv in url_tag_values:
        value = tv.get("value", "")
        # Extract domain from URL
        m = re.match(r"https?://([^/:]+)", value)
        if m:
            domains.append(m.group(1).lower())

    if domains:
        counter = Counter(domains)
        total = len(domains)
        most_common_domain, most_common_count = counter.most_common(1)[0]
        ratio = most_common_count / total

        result.details["top_domain"] = most_common_domain
        result.details["top_domain_ratio"] = round(ratio, 2)
        result.details["unique_domains"] = len(counter)

        if ratio >= 0.9 and not _is_known_domain(most_common_domain):
            if not result.is_fork or result.confidence < 0.6:
                result.is_fork = True
                result.confidence = max(result.confidence, 0.6)
                if result.trigger == "":
                    result.trigger = "domain_cluster"
            if verbose:
                print(f"  → Domain: {ratio:.0%} from {most_common_domain} — non-customer domain ⚠️")
        elif verbose:
            if len(counter) > 1:
                print(f"  → Domain: mixed ({len(counter)} unique domains) ✓")
            elif _is_known_domain(most_common_domain):
                print(f"  → Domain: {most_common_domain} — known domain ✓")
    elif verbose:
        print("  → Domain: no URL data available")

    # -- 3. Version string check ----------------------------------------
    for rel in releases:
        version = _extract_version_from_release(rel)
        if version:
            result.details["version"] = version
            if not OFFICIAL_VERSION_RE.fullmatch(version):
                if not result.is_fork or result.confidence < 0.7:
                    result.is_fork = True
                    result.confidence = max(result.confidence, 0.7)
                    if result.trigger == "":
                        result.trigger = "version_string"
                if verbose:
                    print(f"  → Version: \"{version}\" — non-standard version string ⚠️")
                break
            elif verbose:
                print(f"  → Version: \"{version}\" ✓")

    if not result.is_fork and verbose:
        print("  → OFFICIAL (all checks passed)")

    return result
