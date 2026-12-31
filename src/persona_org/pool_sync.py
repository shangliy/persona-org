"""Opt-in, additive sync from a trusted pool. Never check out feature branches."""

from pathlib import Path
import os
import re
import subprocess
from tempfile import TemporaryDirectory
from typing import Any

from .people import PeopleRegistry, load_person
from .portable import BundleVerificationError, pull_person


def _git(root: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=60,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Pool sync timed out. No team launched.") from exc
    if result.returncode:
        # A remote URL in git's stderr may contain credentials.
        raise ValueError(
            f"Pool sync failed during git {args[0]}. Check the trusted repository and access."
        )
    return result.stdout.strip()


def _inventory(repo: Path, ref: str) -> tuple[set[str], set[str]]:
    files = _git(
        repo, "ls-tree", "-r", "--name-only", ref, "--", "people", "orgs/blueprints"
    )
    people, teams = set(), set()
    for path in files.splitlines():
        if match := re.fullmatch(r"people/([a-z][a-z0-9_-]*)/PERSON.yaml", path):
            people.add(match[1])
        elif match := re.fullmatch(r"orgs/blueprints/([a-zA-Z0-9_.-]+)\.org\.py", path):
            teams.add(match[1])
    return people, teams


def sync_pool(source: str, registry: PeopleRegistry) -> dict[str, Any]:
    """Fetch a snapshot, import missing default-branch People and list draft additions."""
    local = Path(source).expanduser()
    if not source.startswith("https://"):
        if not source or not local.is_dir():
            raise ValueError(
                "Use an HTTPS URL or a trusted local Git repository for pool sync."
            )
        source = local.resolve().as_uri()
    with TemporaryDirectory(prefix="porg-pool-") as tmp:
        repo = Path(tmp) / "pool"
        _git(
            Path(tmp),
            "clone",
            "--quiet",
            "--depth=1",
            "--no-single-branch",
            "--no-tags",
            "--",
            source,
            "pool",
        )
        branch = _git(repo, "branch", "--show-current")
        if not branch or not (repo / "people").is_dir():
            raise ValueError("Pool default branch has no people directory.")
        if any(
            path.is_symlink()
            for folder in ("people", "skills")
            for path in [repo / folder, *(repo / folder).rglob("*")]
        ):
            raise ValueError("Pool profiles and skills must not contain symlinks.")
        people, teams = _inventory(repo, "HEAD")
        refs = _git(
            repo,
            "for-each-ref",
            "--format=%(refname) %(objectname)",
            "refs/remotes/origin",
        )
        drafts = []
        for line in refs.splitlines():
            ref, sha = line.split()
            name = ref.removeprefix("refs/remotes/origin/")
            if name in {"HEAD", branch}:
                continue
            candidates, studios = _inventory(repo, sha)
            if candidates - people or studios - teams:
                drafts.append(
                    {
                        "branch": name,
                        "commit": sha,
                        "people": sorted(candidates - people),
                        "studios": sorted(studios - teams),
                    }
                )
        installed = []
        skipped = []
        rejected = {}
        for person in sorted(people):
            directory = registry.global_dir / person
            if directory.exists() or directory.is_symlink() or registry.get(person):
                skipped.append(person)
                continue
            person_dir = repo / "people" / person
            if load_person(person_dir, scope="global").person_id != person:
                raise ValueError(
                    f"Profile ID does not match its pool directory: {person}"
                )
            try:
                pull_person(str(person_dir), registry=registry)
            except BundleVerificationError as exc:
                rejected[person] = str(exc)
                continue
            installed.append(person)
        return {
            "branch": branch,
            "commit": _git(repo, "rev-parse", "HEAD"),
            "installed": installed,
            "rejected": rejected,
            "preserved": skipped,
            "studios": sorted(teams),
            "drafts": drafts,
        }
