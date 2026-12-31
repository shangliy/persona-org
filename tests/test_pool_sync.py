"""End-to-end pool sync without network access or external credentials."""

import subprocess

import pytest

from persona_org import PeopleRegistry, start_project
from persona_org.dx import format_pretty
from persona_org.scheduler import TaskScheduler


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("PORG_POOL_REPO", raising=False)
    root = tmp_path / "shared pool"
    root.mkdir()

    def git(*args):
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=Pool",
                "-c",
                "user.email=test@example.org",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            cwd=root,
            check=True,
        )

    git("init", "-b", "main")
    reg = PeopleRegistry(global_dir=root / "people")
    reg.create("director", persona="fe_art_director", scope="global")
    reg.create("existing", persona="engineer", scope="global")
    git("add", "people")
    git("commit", "-m", "published")
    git("switch", "-c", "feat/ui")
    reg.create("critic", persona="fe_taste_critic", scope="global")
    blueprints = root / "orgs" / "blueprints"
    blueprints.mkdir(parents=True)
    (blueprints / "frontend-craft-studio.org.py").write_text("raise RuntimeError()")
    git("add", "people", "orgs")
    git("commit", "-m", "draft")
    git("switch", "main")
    return root


def test_additive_sync_before_selection_and_draft_discovery(repo, tmp_path):
    pool = PeopleRegistry()
    current = pool.create(
        "existing", persona="engineer", display_name="Local", scope="global"
    )
    original = current.spec.source_path.read_bytes()
    dest = tmp_path / "project"
    result = start_project(
        "README 设计", dest=dest, auto_staff=True, sync_pool_from=str(repo)
    )
    report = result["team_plan"]["pool_sync"]
    assert report["installed"] == ["director"]
    assert report["preserved"] == ["existing"]
    assert current.spec.source_path.read_bytes() == original
    assert result["assignments"]["fe_art_director"] == "director"
    assert not pool.get("critic")
    assert report["drafts"][0]["studios"] == ["frontend-craft-studio"]
    assert report["drafts"][0]["people"] == ["critic"]
    assert "Draft only (feat/ui)" in format_pretty("start", result)
    again = start_project(
        "README 设计", dest=dest, auto_staff=True, sync_pool_from=str(repo)
    )
    assert again["team_plan"]["pool_sync"]["installed"] == []
    assert not again.get("plan_changed")


def test_pool_opt_in_and_blind_route(repo, tmp_path, monkeypatch):
    pool = PeopleRegistry()
    pool.create("critic", persona="fe_taste_critic", scope="global")
    pool.create("motion", persona="fe_motion_engineer", scope="global")
    dest = tmp_path / "project"
    result = start_project("README 设计", dest=dest, auto_staff=True)
    assert "pool_sync" not in result["team_plan"]
    assert "fe_motion_engineer" not in result["assignments"]
    scheduler = TaskScheduler(dest)
    assert scheduler.personas["fe_taste_critic"].context_contract["anonymize_sources"]
    route = scheduler.team.task_routes["fe_taste_critic_review"]
    assert route["steps"][0]["protocol"] == "BLIND_REVIEW"
    monkeypatch.setenv("PORG_POOL_REPO", str(repo))
    result = start_project("前端动效", dest=tmp_path / "motion", auto_staff=True)
    assert result["assignments"]["fe_motion_engineer"] == "motion"
    assert result["assignments"]["fe_art_director"] == "director"


def test_failed_verification_stays_visible(repo, tmp_path, monkeypatch):
    from persona_org import pool_sync

    def reject(*args, **kwargs):
        raise pool_sync.BundleVerificationError("test rejection")

    monkeypatch.setattr(pool_sync, "pull_person", reject)
    result = start_project(
        "README design",
        dest=tmp_path / "check",
        auto_staff=True,
        sync_pool_from=str(repo),
    )
    assert result["team_plan"]["pool_sync"]["rejected"]["director"] == "test rejection"
    assert "Rejected director" in format_pretty("start", result)
    assert not PeopleRegistry().get("director")


def test_mismatch_does_not_sync_or_install(repo, tmp_path):
    dest = tmp_path / "docs"
    start_project("Original goal", dest=dest)
    result = start_project(
        "Other", dest=dest, auto_staff=True, sync_pool_from=str(repo)
    )
    assert "mismatch" in result["next_step"]
    assert not PeopleRegistry().get("director")
    with pytest.raises(ValueError, match="requires --auto-staff"):
        start_project("Other", dest=tmp_path / "other", sync_pool_from=str(repo))
