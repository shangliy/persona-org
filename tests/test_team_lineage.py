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
