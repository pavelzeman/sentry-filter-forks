# sentry-filter-forks

Automated triage tool for identifying Sentry issues originating from forked Mattermost deployments.

## Problem Statement

Mattermost is open-source software, which means anyone can fork and deploy it. When these forked deployments have Sentry error reporting enabled (often with the default DSN keys baked into the build), their errors flow into Mattermost's official Sentry organization (`mattermost-mr`). This creates significant noise in the triage queue:

- **Volume**: Fork-originated issues can account for a substantial portion of unresolved issues
- **Wasted effort**: Engineers spend time investigating issues that don't affect official deployments
- **Signal dilution**: Real customer-impacting bugs get buried under fork noise
- **Misleading metrics**: Error counts and trends become unreliable

## Strategic Options

There are four approaches to solving fork noise in Sentry, each with different trade-offs:

### Option 1: Sentry Inbound Filters (Zero Code, Limited)

Use Sentry's built-in inbound data filters to drop events before they're stored.

- **Pros**: No code changes, immediate effect, free
- **Cons**: Limited filtering criteria (IP, release, error message patterns); can't filter by "is this an official build?" without a distinguishing marker; risk of false positives
- **Best for**: Quick wins on obvious patterns (e.g., blocking known fork domains)

### Option 2: Custom Sentry Tag + Server-Side Filter ⭐ (Long-Term, Needs Upstream PR)

Add a build-time or runtime tag (e.g., `deployment:official`) to Sentry events in the Mattermost codebase. Official builds set this tag; forks don't (or set `deployment:fork`). Then filter in Sentry by this tag.

- **Pros**: Definitive signal, no heuristics needed, scales perfectly
- **Cons**: Requires a PR to Mattermost server/mobile/desktop repos; needs buy-in from the team; tag must survive forks (can't be easily spoofed)
- **Best for**: **This is the recommended long-term solution.** Once implemented, fork triage becomes trivial.
- **Implementation**: Add a Sentry `beforeSend` hook that attaches a tag derived from a build-time secret or signed token that only official CI produces.

### Option 3: Automated Triage Tool (This Repo — Immediate Relief)

A CLI tool that retroactively scans Sentry issues, applies heuristics to detect fork-originated issues, and tags or ignores them.

- **Pros**: Works today, no upstream changes needed, configurable heuristics
- **Cons**: Heuristic-based (some false positives/negatives), runs after-the-fact, requires periodic execution
- **Best for**: Immediate relief while Option 2 is being implemented

### Option 4: Separate DSN Keys (Cleanest but Requires Build/Licensing Changes)

Issue unique DSN keys per deployment type. Official builds use one DSN; community/fork builds use another (or none).

- **Pros**: Complete separation, clean data
- **Cons**: Requires build pipeline changes, DSN management, possibly licensing/contractual changes for how Sentry keys are distributed
- **Best for**: Organizations with strict data separation requirements

---

## This Tool (Option 3)

This repository implements **Option 3** — an automated triage tool that scans your Sentry projects and identifies issues likely originating from forked deployments.

## Installation

```bash
# Clone the repository
git clone https://github.com/pavelzeman/sentry-filter-forks.git
cd sentry-filter-forks

# Install dependencies
pip install -r requirements.txt

# Or install as a package
pip install -e .
```

## Usage

```bash
# Dry run — report only, don't modify anything in Sentry
python -m sentry_fork_triage --dry-run

# Dry run with verbose output (shows per-issue analysis details)
python -m sentry_fork_triage --dry-run --verbose

# Apply tags and ignore fork issues in Sentry
python -m sentry_fork_triage --apply

# Scan specific projects only
python -m sentry_fork_triage --dry-run --projects mattermost-server mattermost-desktop

# Use custom org
python -m sentry_fork_triage --dry-run --sentry-org my-org
```

## Configuration

### Required Tokens

| Input | Env Var | CLI Flag | Description |
|-------|---------|----------|-------------|
| Sentry Auth Token | `SENTRY_TOKEN` | `--sentry-token` | Sentry user/org auth token with project:read, event:read, event:admin scopes |
| GitHub PAT | `GITHUB_TOKEN` | `--github-token` | GitHub personal access token for checking commit existence in official repos |

### CLI Options

| Flag | Default | Description |
|------|---------|-------------|
| `--sentry-org` | `mattermost-mr` | Sentry organization slug |
| `--projects` | All non-test projects | Space-separated list of Sentry project slugs to scan |
| `--dry-run` | Off | Report findings without modifying Sentry |
| `--apply` | Off | Apply `fork:true` tag and auto-ignore identified fork issues |
| `--verbose` | Off | Show detailed per-issue analysis |
| `--cache-dir` | `.cache/` | Directory for caching GitHub commit lookups |
| `--max-events` | `50` | Max events to fetch per issue for analysis |

### Default Projects

When `--projects` is not specified, these projects are scanned:

- `mattermost-server`
- `mattermost-desktop`
- `mattermost-mobile-ios`
- `mattermost-mobile-android`

## How Detection Works

The tool uses three complementary heuristics to identify fork-originated issues. Each heuristic produces a confidence score, and issues are flagged when the combined score exceeds a threshold.

### 1. Release Hash Check (Strongest Signal)

Every Sentry event includes a `release` field, which typically contains a Git commit hash or version string. The tool:

1. Extracts the commit hash from the release field
2. Checks if that commit exists in any official Mattermost release tag via the GitHub API
3. If the commit is **not found** in any official release, it's a strong indicator of a fork

**Confidence**: High (0.9) — A commit not in any official release is almost certainly from a fork.

### 2. Domain Clustering

The tool analyzes the `url` tag from events associated with each issue:

1. Collects all unique domains from event URLs
2. If 90%+ of events come from a single domain that is **not** a known Mattermost customer domain, the issue is flagged
3. Known official domains are excluded (e.g., `*.mattermost.com`, `*.cloud.mattermost.com`)

**Confidence**: Medium (0.6) — Could be a legitimate single-customer issue, but unusual concentration suggests a fork deployment.

### 3. Version String Analysis

Official Mattermost releases follow a strict semver pattern (e.g., `v9.11.0`, `v10.0.1`). The tool:

1. Extracts version strings from the release field
2. Checks if the version matches the official semver pattern
3. Custom build strings (e.g., `my-company-mm-v1.2`, `dev-build-abc123`) are flagged

**Confidence**: Medium (0.7) — Custom version strings strongly suggest a fork, but some internal builds may also have non-standard versions.

### Scoring

Each heuristic contributes a weighted score. An issue is flagged as fork-originated if:

- **Release hash check** fails (commit not in official releases): +0.9
- **Domain clustering** triggers (90%+ from single non-customer domain): +0.6
- **Version string** is non-standard: +0.7

An issue is flagged if any single heuristic triggers (scores are not additive — the highest confidence signal wins). The report shows which heuristics triggered for each issue.

## Example Output

```
$ python -m sentry_fork_triage --dry-run --verbose

sentry-filter-forks v0.1.0
==========================
Scanning org: mattermost-mr
Projects: mattermost-server, mattermost-desktop, mattermost-mobile-ios, mattermost-mobile-android
Mode: DRY RUN (no changes will be made)

[mattermost-server] Fetching unresolved issues... 142 found
[mattermost-server] Analyzing issue MATTERMOST-SERVER-1234: "panic: runtime error: index out of range"
  → Release: abc123def456 — NOT found in official releases ⚠️
  → Domain: 100% from chat.example-corp.ru — non-customer domain ⚠️
  → Version: "custom-9.8.0-mod" — non-standard version string ⚠️
  → FORK DETECTED (confidence: 0.9, trigger: release_hash)

[mattermost-server] Analyzing issue MATTERMOST-SERVER-5678: "sql: database is closed"
  → Release: def789abc012 — found in v9.11.2 ✓
  → Domain: mixed (45 unique domains) ✓
  → Version: "9.11.2" ✓
  → OFFICIAL (all checks passed)

...

=== FORK TRIAGE REPORT ===

Project: mattermost-server
  Fork issues found: 23 / 142 (16.2%)

  Issue ID    | Title                                    | Confidence | Trigger
  ------------|------------------------------------------|------------|----------------
  SRV-1234    | panic: runtime error: index out of range | 0.9        | release_hash
  SRV-2345    | connection refused to custom-db          | 0.9        | release_hash
  SRV-3456    | plugin crash: custom-plugin-v2           | 0.7        | version_string
  ...

Project: mattermost-desktop
  Fork issues found: 5 / 38 (13.2%)
  ...

TOTAL: 34 fork issues identified across 4 projects
  → DRY RUN: No changes applied. Use --apply to tag and ignore these issues.
```

## Development

```bash
# Run tests
python -m pytest tests/

# Type checking
mypy sentry_fork_triage/

# Linting
ruff check sentry_fork_triage/
```

## License

MIT
