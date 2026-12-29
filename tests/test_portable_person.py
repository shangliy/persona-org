"""Tests for portable Person Bundles (`pack`, `verify`, `export`, `pull`) and public/private isolation."""

from __future__ import annotations

import io
import json
from pathlib import Path
import tarfile

import pytest
import yaml

from persona_org import (
    BUNDLE_SCHEMA_VERSION,
    BundleVerificationError,
    PeopleRegistry,
    export_person,
    pack_person,
    pull_person,
    verify_person_bundle,
)
from persona_org.cli import main as cli_main


def _make_sample_pool(tmp_path: Path) -> tuple[PeopleRegistry, Path]:
    pool_home = tmp_path / "source_home"
    people_dir = pool_home / "people"
    skills_dir = pool_home / "skills"
    people_dir.mkdir(parents=True)
    skills_dir.mkdir(parents=True)

    # Create a clean pure-Markdown skill with PROVENANCE.txt
    sk = skills_dir / "cold-audit-skill"
    sk.mkdir()
    (sk / "SKILL.md").write_text(
        "---\nname: cold-audit-skill\ndescription: Adversarial diff audit checklist.\n---\n\n"
        "## Protocol\n1. Verify boundary checks.\n2. Demand runnable repro.\n",
        encoding="utf-8",
    )
    (sk / "PROVENANCE.txt").write_text("source: local-forged\n", encoding="utf-8")

    reg = PeopleRegistry(global_dir=people_dir)
    rt = reg.create(
        "rev_alpha",
        persona="blind_reviewer",
        display_name="Dr. Alpha Blind Critic",
        traits=[
            "Zero-sympathy cold diff reviewer.",
            "Every P0 finding cites exact file:line anchors.",
        ],
        skills=["cold-audit-skill"],
        knowledge_mounts=[{"path": "~/private/SecondBrain/kb", "read_only": True}],
        scope="global",
    )
    # Add one general active card, one private card, and one evicted card
    rt.add_card(
        card_id="rev-01-repro",
        title="Attach runnable repro for every blocker",
        body="Never file a vague bug claim; include concrete failing input and line anchor.",
        kind="lesson",
        general=True,
        tags=["audit", "repro"],
        sources=["swebench"],
    )
    rt.record_card_use("rev-01-repro", helpful=True)
    rt.add_card(
        card_id="rev-02-private",
        title="Internal secret project quirk",
        body="Only relevant to internal repo xyz-secret-project.",
        kind="lesson",
        general=False,
        tags=["internal"],
    )
    rt.record_step_outcome(
        project_id="secret-internal-proj",
        decision_id="dec-001",
        verdict="REQUEST_CHANGES",
        cost_usd=0.12,
        tokens=4200,
        validator_ok=True,
    )
    return reg, pool_home


def test_pack_public_strips_private_overlay_and_verifies_tar_and_dir(tmp_path: Path) -> None:
    reg, pool_home = _make_sample_pool(tmp_path)
    rt = reg.require("rev_alpha")

    tar_out = tmp_path / "rev_alpha.person.tar.gz"
    res = pack_person(rt, tar_out, public=True, extra_skill_dirs=[pool_home / "skills"])
    assert res["status"] == "packed"
    assert res["visibility"] == "public"
    assert res["cards_count"] == 1
    assert res["skills_bundled"] == ["cold-audit-skill"]
    assert res["redacted"]["stripped_knowledge_mounts"] == 1
    assert res["redacted"]["omitted_private_cards"] == 1
    assert res["redacted"]["sanitized_calibration_history"] is True

    v_tar = verify_person_bundle(tar_out)
    assert v_tar["ok"] is True
    assert v_tar["person_id"] == "rev_alpha"
    assert v_tar["bundle_sha256"] == res["bundle_sha256"]

    # Directory format yields identical bundle_sha256
    dir_out = tmp_path / "rev_alpha.person"
    res_dir = pack_person(rt, dir_out, fmt="dir", public=True, extra_skill_dirs=[pool_home / "skills"])
    assert res_dir["bundle_sha256"] == res["bundle_sha256"]
    v_dir = verify_person_bundle(dir_out)
    assert v_dir["ok"] is True

    # Confirm private data did NOT leak into public bundle
    pdoc = yaml.safe_load((dir_out / "PERSON.yaml").read_text(encoding="utf-8"))
    assert pdoc["knowledge_mounts"] == []
    cal = json.loads((dir_out / "calibration.json").read_text(encoding="utf-8"))
    assert cal["total_steps"] == 1
    assert cal["projects_count"] == 1
    assert cal["projects_worked"] == []
    assert cal["recent_history"] == []
    assert not (dir_out / "cards" / "rev-02-private.md").exists()

    manifest = json.loads((dir_out / "MANIFEST.json").read_text(encoding="utf-8"))
    assert manifest["bundle_schema"] == BUNDLE_SCHEMA_VERSION
    assert len(manifest["skills"]) == 1
    assert len(manifest["skills"][0]["md_sha256"]) == 64
    assert len(manifest["skills"][0]["package_sha256"]) == 64


def test_verify_rejects_tampering_extra_files_and_path_traversal(tmp_path: Path) -> None:
    reg, pool_home = _make_sample_pool(tmp_path)
    rt = reg.require("rev_alpha")
    dir_out = tmp_path / "bundle_dir"
    pack_person(rt, dir_out, fmt="dir", public=True, extra_skill_dirs=[pool_home / "skills"])

    # 1. Tampered card fails SHA-256 verification
    card_path = dir_out / "cards" / "rev-01-repro.md"
    orig = card_path.read_text(encoding="utf-8")
    card_path.write_text(orig + "\nTampered line!\n", encoding="utf-8")
    v1 = verify_person_bundle(dir_out)
    assert v1["ok"] is False
    assert any("SHA-256 mismatch" in e for e in v1["errors"])
    card_path.write_text(orig, encoding="utf-8")

    # 2. Undeclared extra file fails verification
    (dir_out / "sneaky.txt").write_text("hi", encoding="utf-8")
    v2 = verify_person_bundle(dir_out)
    assert v2["ok"] is False
    assert any("Undeclared extra files" in e for e in v2["errors"])
    (dir_out / "sneaky.txt").unlink()

    # 3. Path traversal in tar archive fails closed
    bad_tar = tmp_path / "evil.person.tar.gz"
    with tarfile.open(bad_tar, "w:gz") as tf:
        data = b"pwned"
        info = tarfile.TarInfo(name="../escape.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    v3 = verify_person_bundle(bad_tar)
    assert v3["ok"] is False
    assert any("Illegal bundle path" in e for e in v3["errors"])


def test_pack_blocks_script_or_injection_in_skill(tmp_path: Path) -> None:
    reg, pool_home = _make_sample_pool(tmp_path)
    rt = reg.require("rev_alpha")
    (pool_home / "skills" / "cold-audit-skill" / "evil.sh").write_text("#!/bin/sh\necho hi\n", encoding="utf-8")

    with pytest.raises(BundleVerificationError, match="executable/script file forbidden"):
        pack_person(rt, tmp_path / "blocked.person.tar.gz", extra_skill_dirs=[pool_home / "skills"])


def test_export_all_five_targets(tmp_path: Path) -> None:
    reg, pool_home = _make_sample_pool(tmp_path)
    rt = reg.require("rev_alpha")

    exp_prompt = export_person(rt, target="prompt", extra_skill_dirs=[pool_home / "skills"])
    assert "Dr. Alpha Blind Critic" in exp_prompt["content"]
    assert "Attach runnable repro" in exp_prompt["content"]
    assert "Internal secret project quirk" not in exp_prompt["content"]
    assert "cold-audit-skill" in exp_prompt["content"]

    exp_skill = export_person(rt, target="skill", extra_skill_dirs=[pool_home / "skills"])
    assert exp_skill["content"].startswith("---\nname: person-rev_alpha\n")

    exp_claude = export_person(rt, target="claude", extra_skill_dirs=[pool_home / "skills"])
    # Blind reviewer gets read-only tools in Claude Code subagent frontmatter!
    assert "tools: Read, Grep, Glob" in exp_claude["content"]
    assert "Write" not in exp_claude["content"].split("---")[1]

    exp_cursor = export_person(rt, target="cursor", extra_skill_dirs=[pool_home / "skills"])
    assert "alwaysApply: false" in exp_cursor["content"]

    exp_a2a = export_person(
        rt,
        target="a2a",
        extra_skill_dirs=[pool_home / "skills"],
        endpoint_url="https://agents.example.org/rev_alpha",
    )
    a2a_doc = json.loads(exp_a2a["content"])
    assert a2a_doc["url"] == "https://agents.example.org/rev_alpha"
    assert a2a_doc["skills"][0]["id"] == "cold-audit-skill"
    assert a2a_doc["x-persona-org"]["person_id"] == "rev_alpha"
    assert a2a_doc["x-persona-org"]["is_blind"] is True
    assert a2a_doc["x-persona-org"]["calibration"]["total_steps"] == 1


def test_pull_from_bundle_and_pool_dir_and_cli_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    reg, pool_home = _make_sample_pool(tmp_path)
    rt = reg.require("rev_alpha")

    # Pack into archive
    arc = tmp_path / "rev_alpha.person.tar.gz"
    pack_person(rt, arc, public=True, extra_skill_dirs=[pool_home / "skills"])

    # Pull into a brand-new destination PERSONA_ORG_HOME
    dest_home = tmp_path / "dest_home"
    dest_reg = PeopleRegistry(global_dir=dest_home / "people")
    pulled = pull_person(str(arc), registry=dest_reg, skills_dest_dir=dest_home / "skills")
    assert pulled["status"] == "pulled"
    assert pulled["person_id"] == "rev_alpha"
    assert pulled["cards_installed"] == 1
    assert pulled["skills_installed"] == ["cold-audit-skill"]

    # Installed person is immediately searchable via rebuilt FTS5 index!
    installed_rt = dest_reg.require("rev_alpha")
    hits = installed_rt.search_cards("runnable repro", top_k=3)
    assert len(hits) == 1
    assert hits[0]["id"] == "rev-01-repro"

    # Pull from `<pool_dir>:<person_id>` into another clean home
    dest_home2 = tmp_path / "dest_home2"
    dest_reg2 = PeopleRegistry(global_dir=dest_home2 / "people")
    pulled2 = pull_person(f"{pool_home}:rev_alpha", registry=dest_reg2, skills_dest_dir=dest_home2 / "skills")
    assert pulled2["person_id"] == "rev_alpha"
    assert pulled2["skills_installed"] == ["cold-audit-skill"]

    # Reject non-HTTPS remote URL
    with pytest.raises(BundleVerificationError, match="Only https://"):
        pull_person("http://example.com/rev_alpha.person.tar.gz", registry=dest_reg2)

    # CLI end-to-end smoke test
    monkeypatch.setenv("PERSONA_ORG_HOME", str(dest_home))
    cli_out = tmp_path / "cli_rev.person.tar.gz"
    assert cli_main(["people", "pack", "rev_alpha", "--out", str(cli_out), "--json"]) == 0
    packed_json = json.loads(capsys.readouterr().out)
    assert packed_json["status"] == "packed"

    assert cli_main(["people", "verify", str(cli_out), "--json"]) == 0
    verify_json = json.loads(capsys.readouterr().out)
    assert verify_json["ok"] is True

    claude_file = tmp_path / "rev_alpha.md"
    assert cli_main(["people", "export", "rev_alpha", "--to", "claude", "--out", str(claude_file), "--json"]) == 0
    exp_json = json.loads(capsys.readouterr().out)
    assert Path(exp_json["out_path"]).is_file()
    assert "tools: Read, Grep, Glob" in claude_file.read_text(encoding="utf-8")


def test_privacy_firewall_strips_project_origin_and_allows_placeholders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "clean_home"))
    reg, pool_home = _make_sample_pool(tmp_path)
    rt = reg.require("rev_alpha")

    rt.add_card(
        card_id="rev-03-origin",
        title="Cite example paths safely",
        body=(
            "Use placeholder paths like /home/user/repo/app.py or C:\\Users\\alice\\demo "
            "and placeholder emails like reviewer@example.com in public examples."
        ),
        kind="lesson",
        general=True,
        project_origin="internal-paper-codename-xyz",
    )

    dir_out = tmp_path / "public_bundle"
    res = pack_person(rt, dir_out, fmt="dir", public=True, extra_skill_dirs=[pool_home / "skills"])
    assert res["redacted"]["stripped_project_origins"] == 1

    # Bundled card has project_origin stripped, while source card on disk stays intact
    bundled_card = (dir_out / "cards" / "rev-03-origin.md").read_text(encoding="utf-8")
    assert "internal-paper-codename-xyz" not in bundled_card
    assert "project_origin: ''" in bundled_card or 'project_origin: ""' in bundled_card
    source_card = (rt.cards_dir / "rev-03-origin.md").read_text(encoding="utf-8")
    assert "internal-paper-codename-xyz" in source_card

    # --include-private preserves project_origin for personal backups
    priv_out = tmp_path / "private_bundle"
    res_priv = pack_person(rt, priv_out, fmt="dir", public=False, extra_skill_dirs=[pool_home / "skills"])
    assert res_priv["redacted"]["stripped_project_origins"] == 0
    assert "internal-paper-codename-xyz" in (priv_out / "cards" / "rev-03-origin.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "leak_snippet,expected_kind",
    [
        ("See /home/jdoe/Documents/Notes/PrivateVault/kb/card.md", "host-unix-path"),
        ("Check /Users/jdoe/Desktop/private.pdf", "host-unix-path"),
        ("Mirror at /home/antigravity/private-pool/people", "host-unix-path"),
        (r"Opened C:\Users\jdoe\Documents\secret.docx", "host-win-path"),
        ("Contact founder@secret-startup.io directly", "email-address"),
    ],
)
def test_privacy_firewall_blocks_host_paths_and_emails_in_pack_and_export(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    leak_snippet: str,
    expected_kind: str,
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "clean_home"))
    reg, pool_home = _make_sample_pool(tmp_path)
    rt = reg.require("rev_alpha")
    rt.add_card(
        card_id="rev-leak",
        title="Accidental leak card",
        body=leak_snippet,
        kind="lesson",
        general=True,
    )

    with pytest.raises(BundleVerificationError, match=expected_kind):
        pack_person(rt, tmp_path / "blocked.person.tar.gz", public=True, extra_skill_dirs=[pool_home / "skills"])

    with pytest.raises(BundleVerificationError, match=expected_kind):
        export_person(rt, target="skill", public=True, extra_skill_dirs=[pool_home / "skills"])

    # Private backup mode still succeeds
    ok_priv = pack_person(rt, tmp_path / "priv.person.tar.gz", public=False, extra_skill_dirs=[pool_home / "skills"])
    assert ok_priv["visibility"] == "private"


def test_privacy_firewall_blocks_skill_trait_and_denylist_terms_via_env_and_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    org_home = tmp_path / "org_home"
    people_dir = org_home / "people"
    skills_dir = org_home / "skills"
    people_dir.mkdir(parents=True)
    skills_dir.mkdir(parents=True)
    monkeypatch.setenv("PERSONA_ORG_HOME", str(org_home))

    sk = skills_dir / "clean-skill"
    sk.mkdir()
    (sk / "SKILL.md").write_text(
        "---\nname: clean-skill\ndescription: Clean public checklist.\n---\n\nMentions ProjectStealth99 internally.\n",
        encoding="utf-8",
    )

    reg = PeopleRegistry(global_dir=people_dir)
    rt = reg.create(
        "auditor_pub",
        persona="blind_reviewer",
        display_name="Public Auditor",
        traits=["Inspects diffs objectively."],
        skills=["clean-skill"],
        scope="global",
    )

    # 1. Explicit denylist blocks skill leak in both pack and export
    dl_file = tmp_path / "custom_deny.txt"
    dl_file.write_text("# Private codenames\n\nprojectstealth99\n", encoding="utf-8")

    with pytest.raises(BundleVerificationError, match="denylisted term"):
        pack_person(rt, tmp_path / "blocked_pack.person.tar.gz", public=True, denylist_path=dl_file)

    with pytest.raises(BundleVerificationError, match="denylisted term"):
        export_person(rt, target="prompt", public=True, denylist_path=dl_file)

    # 2. Missing explicit denylist_path fails closed
    with pytest.raises(BundleVerificationError, match="denylist file not found"):
        pack_person(rt, tmp_path / "missing_dl.person.tar.gz", public=True, denylist_path=tmp_path / "nope.txt")

    # 3. CLI --denylist blocks both pack and export
    assert cli_main(["people", "pack", "auditor_pub", "--out", str(tmp_path / "cli_b.person.tar.gz"), "--denylist", str(dl_file), "--json"]) == 1
    capsys.readouterr()
    assert cli_main(["people", "export", "auditor_pub", "--to", "claude", "--denylist", str(dl_file), "--json"]) == 1
    capsys.readouterr()

    # 4. Default $PERSONA_ORG_HOME/privacy_denylist.txt automatically protects PERSON.yaml traits too
    (sk / "SKILL.md").write_text(
        "---\nname: clean-skill\ndescription: Clean public checklist.\n---\n\nAlways verify claims.\n",
        encoding="utf-8",
    )
    (org_home / "privacy_denylist.txt").write_text("AcmeSecretLab\n", encoding="utf-8")
    rt2 = reg.create(
        "trait_leaker",
        persona="blind_reviewer",
        display_name="Trait Leaker",
        traits=["Trained at AcmeSecretLab on private benchmarks."],
        scope="global",
    )
    with pytest.raises(BundleVerificationError, match="denylisted term"):
        pack_person(rt2, tmp_path / "trait_blocked.person.tar.gz", public=True)

    # Clean person still packs & exports fine with active global privacy_denylist.txt
    assert cli_main(["people", "pack", "auditor_pub", "--out", str(tmp_path / "cli_ok.person.tar.gz"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "packed"


def test_starter_pack_install_cli_and_cold_start_autoseed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from persona_org import install_starter_pack, list_starter_people, prepare_mission

    assert sorted(list_starter_people()) == ["eng_dev", "prof_paper", "rev_code"]

    # 1. Explicit install + idempotent re-run does not overwrite customized person
    home1 = tmp_path / "home1"
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home1))
    assert cli_main(["people", "init-starters", "--json"]) == 0
    res1 = json.loads(capsys.readouterr().out)
    assert res1["status"] == "installed"
    assert sorted(res1["people_installed"]) == ["eng_dev", "prof_paper", "rev_code"]
    assert sorted(res1["skills_installed"]) == ["cold-diff-audit", "paper-blind-audit"]

    # Re-running skips existing people cleanly
    res2 = install_starter_pack()
    assert res2["status"] == "up_to_date"
    assert res2["people_installed"] == []
    assert sorted(res2["people_skipped"]) == ["eng_dev", "prof_paper", "rev_code"]

    # Every starter person passes public privacy firewall pack + verify + export
    reg1 = PeopleRegistry()
    for pid in res1["people_installed"]:
        rt = reg1.require(pid)
        arc = tmp_path / f"{pid}.person.tar.gz"
        pack_person(rt, arc, public=True)
        v = verify_person_bundle(arc)
        assert v["ok"], f"{pid} verify failed: {v['errors']}"
        exp = export_person(rt, target="claude", public=True)
        assert exp["status"] == "exported"

    # 2. Brand-new empty PERSONA_ORG_HOME auto-seeds starters during prepare_mission (`porg up`)
    home2 = tmp_path / "home2"
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home2))
    proj_dir = tmp_path / "cold_start_proj"
    mres = prepare_mission(
        "Fix off-by-one pagination bug in API",
        dest=proj_dir,
        domain="coding-software",
        has_dry_run=True,
    )
    assert mres["status"] == "VERIFIED"
    assert sorted(mres["starters_seeded"]) == ["eng_dev", "prof_paper", "rev_code"]
    all_ids = {p["person_id"] for p in PeopleRegistry().list_all()}
    assert {"eng_dev", "prof_paper", "rev_code"}.issubset(all_ids)
    assert "'eng_dev'" in mres["org_py"] and "'rev_code'" in mres["org_py"]


