"""CLI entry point for sentry-filter-forks."""

from __future__ import annotations

import argparse
import os
import sys

from sentry_fork_triage import __version__
from sentry_fork_triage.detector import DetectionResult, analyze_issue
from sentry_fork_triage.github_client import GitHubClient
from sentry_fork_triage.sentry_client import SentryClient

DEFAULT_PROJECTS = [
    "mattermost-server",
    "mattermost-desktop",
    "mattermost-mobile-ios",
    "mattermost-mobile-android",
]

DEFAULT_ORG = "mattermost-mr"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sentry-filter-forks",
        description="Identify and triage Sentry issues from forked Mattermost deployments.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    # Tokens
    p.add_argument("--sentry-token", default=os.environ.get("SENTRY_TOKEN", ""),
                    help="Sentry auth token (default: $SENTRY_TOKEN)")
    p.add_argument("--github-token", default=os.environ.get("GITHUB_TOKEN", ""),
                    help="GitHub PAT (default: $GITHUB_TOKEN)")

    # Org / projects
    p.add_argument("--sentry-org", default=DEFAULT_ORG,
                    help=f"Sentry organization slug (default: {DEFAULT_ORG})")
    p.add_argument("--projects", nargs="+", default=DEFAULT_PROJECTS,
                    help="Sentry project slugs to scan")

    # Mode
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true",
                      help="Report only, don't modify Sentry")
    mode.add_argument("--apply", action="store_true",
                      help="Tag and ignore fork issues in Sentry")

    # Options
    p.add_argument("--verbose", "-v", action="store_true",
                   help="Show detailed per-issue analysis")
    p.add_argument("--cache-dir", default=".cache",
                   help="Directory for caching GitHub commit lookups")
    p.add_argument("--max-events", type=int, default=50,
                   help="Max events to fetch per issue")

    return p


def print_report(results_by_project: dict[str, list[DetectionResult]], apply_mode: bool) -> None:
    """Print the final triage report."""
    print("\n=== FORK TRIAGE REPORT ===\n")

    total_fork = 0
    total_issues = 0

    for project, results in results_by_project.items():
        fork_results = [r for r in results if r.is_fork]
        total_fork += len(fork_results)
        total_issues += len(results)

        print(f"Project: {project}")
        print(f"  Fork issues found: {len(fork_results)} / {len(results)} ({len(fork_results)/max(len(results),1)*100:.1f}%)")

        if fork_results:
            print()
            print(f"  {'Issue ID':<14} {'Title':<45} {'Conf':<6} {'Trigger'}")
            print(f"  {'-'*13}  {'-'*44}  {'-'*5} {'-'*20}")
            for r in fork_results:
                title = r.title[:44] if len(r.title) > 44 else r.title
                print(f"  {r.issue_id:<14} {title:<45} {r.confidence:<6.1f} {r.trigger}")
        print()

    print(f"TOTAL: {total_fork} fork issues identified across {len(results_by_project)} projects")
    if apply_mode:
        print("  → Changes applied: fork issues have been ignored in Sentry.")
    else:
        print("  → DRY RUN: No changes applied. Use --apply to tag and ignore these issues.")


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)

    if not args.sentry_token:
        print("Error: Sentry token required. Set SENTRY_TOKEN or use --sentry-token.", file=sys.stderr)
        sys.exit(1)
    if not args.github_token:
        print("Error: GitHub token required. Set GITHUB_TOKEN or use --github-token.", file=sys.stderr)
        sys.exit(1)

    print(f"sentry-filter-forks v{__version__}")
    print("=" * 40)
    print(f"Scanning org: {args.sentry_org}")
    print(f"Projects: {', '.join(args.projects)}")
    mode_label = "APPLY (changes will be made)" if args.apply else "DRY RUN (no changes will be made)"
    print(f"Mode: {mode_label}")
    print()

    sentry = SentryClient(args.sentry_token, args.sentry_org)
    github = GitHubClient(args.github_token, args.cache_dir)

    results_by_project: dict[str, list[DetectionResult]] = {}

    for project in args.projects:
        print(f"[{project}] Fetching unresolved issues…", end=" ", flush=True)
        try:
            issues = sentry.get_all_project_issues(project)
        except Exception as e:
            print(f"ERROR: {e}")
            continue
        print(f"{len(issues)} found")

        project_results: list[DetectionResult] = []

        for issue in issues:
            issue_id = str(issue["id"])
            title = issue.get("title", "(no title)")

            if args.verbose:
                short_id = issue.get("shortId", issue_id)
                print(f"[{project}] Analyzing {short_id}: \"{title[:60]}\"")

            # Fetch events
            try:
                events = sentry.get_issue_events(issue_id, limit=args.max_events)
            except Exception as e:
                if args.verbose:
                    print(f"  → Error fetching events: {e}")
                events = []

            # Fetch URL tag values
            try:
                url_tags = sentry.get_issue_tags(issue_id, "url")
            except Exception:
                url_tags = []

            result = analyze_issue(issue, events, url_tags, github, verbose=args.verbose)
            project_results.append(result)

            # Apply if requested
            if result.is_fork and args.apply:
                try:
                    sentry.tag_as_fork(issue_id)
                    if args.verbose:
                        print(f"  → IGNORED in Sentry ✅")
                except Exception as e:
                    if args.verbose:
                        print(f"  → Failed to ignore: {e}")

        results_by_project[project] = project_results

    print_report(results_by_project, args.apply)


if __name__ == "__main__":
    main()
