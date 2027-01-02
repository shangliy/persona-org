"""Separate process, fresh pool, no shared experience or network access."""
import json
from pathlib import Path
import sys

from persona_org import PeopleRegistry, start_project

people = json.loads((Path(__file__).resolve().parents[1] / "organization/people.json").read_text())
for role, entries in people.items():
    if isinstance(entries, list):
        entries = {"fixture_" + role: entries}
    for key, skills in entries.items():
        PeopleRegistry().create(key, persona=role, skills=skills)
if "scout" not in people:
    PeopleRegistry().create("evidence", persona="scout", skills=["veriloop-evidence"])
team = start_project(sys.argv[2], dest=Path(sys.argv[1]), auto_staff=True,
                     budget_usd=0, rounds=5)["team_plan"]
plan = team["workflow"]
print(json.dumps(dict(stages=[s["task"] for s in plan["stages"]],
                      gaps=[g["role"] for g in team["gaps"]], evidence=plan["evidence"],
                      recommended=plan["recommended"]), ensure_ascii=False))
