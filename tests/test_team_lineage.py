import yaml
import pytest

from test_organization import project, plan, scheduler


def revise(sched, description):
    path = sched.team.source_path
    data = yaml.safe_load(path.read_text())
    data["description"] = description
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return scheduler(sched.workspace_root)


def test_inherit_three_way_no_private_data_or_authority(project):
    from persona_org.lineage import compare_team, inherit_team
    upstream = project.parent / "base"
    plan(upstream)
    plan(project)
    parent, child = scheduler(upstream), scheduler(project)
    parent = revise(parent, "A durable team mission")
    diff = compare_team(child, parent)
    assert "description" in diff["upstream"]
    assert "assignments" not in diff
    inherit_team(child, parent, diff["version"])
    child = scheduler(project)
    assert child.team.description == parent.team.description
    assert child.project.spec.goal["status"] == "proposed"
    child = revise(child, "Local mission")
    parent = revise(parent, "Next mission")
    change = compare_team(child, parent)
    assert change["conflicts"] == ["description"]
    with pytest.raises(ValueError):
        inherit_team(child, parent, diff["version"])
    with pytest.raises(ValueError):
        inherit_team(child, parent, change["version"])
    inherit_team(child, parent, change["version"], keep=["description"])
    assert scheduler(project).team.description == "Local mission"
    assert compare_team(scheduler(project), parent)["local"] == ["description"]
    assert not (project/"people").exists()


def test_upgrade_cannot_transfer_authority_or_mutate_active_project(project):
    from persona_org.lineage import compare_team, inherit_team
    from test_organization import handover
    upstream = project.parent / "base"
    plan(upstream)
    plan(project)
    parent, child = scheduler(upstream), scheduler(project)
    child.project.set_goal_status("active")
    path = parent.team.source_path
    raw = yaml.safe_load(path.read_text())
    raw["description"] = "A distinct base contract"
    raw["human_gates"]["verdicts_requiring_confirm"] = ["SOMETHING_ELSE"]
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    before = child.team.human_gates
    version = compare_team(child, parent)["version"]
    inherit_team(child, parent, version)
    child = scheduler(project)
    assert child.team.human_gates == before
    assert child.project.spec.goal["confirmed_by"] == []
    assert child.project.spec.goal["status"] == "proposed"
    plan(project)
    child = scheduler(project)
    child.project.set_goal_status("active")
    handover(child)
    with pytest.raises(ValueError, match="in-flight"):
        inherit_team(child, parent, version)


def test_invalid_replacement_leaves_previously_approved_files_intact(project):
    from persona_org.lineage import compare_team, inherit_team
    upstream = project.parent / "base"
    plan(upstream)
    plan(project)
    parent, child = scheduler(upstream), scheduler(project)
    path = parent.team.source_path
    raw = yaml.safe_load(path.read_text())
    raw["roster"].append("unavailable_reviewer")
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    child.project.set_goal_status("active")
    files = [child.project.project_path, child.team.source_path]
    before = [p.read_bytes() for p in files]
    with pytest.raises(ValueError, match="missing local role"):
        inherit_team(child, parent, compare_team(child, parent)["version"])
    assert before == [p.read_bytes() for p in files]
