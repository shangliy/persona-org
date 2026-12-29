# 10-Second Zero-Install Tryouts

Try `persona-org`'s blind critics directly inside **Claude Code**, **Cursor**, **Codex**, or **Antigravity** without installing Python packages first. Every file here is generated via `porg people export --to <host>` and verified by the fail-closed privacy firewall.

## 1. Claude Code Subagent (Read-Only Blind Diff Reviewer)
```bash
mkdir -p .claude/agents
cp tryouts/claude/rev_code.md .claude/agents/rev_code.md
```
Then ask Claude Code: *"Run the `rev_code` subagent to cold-audit my current git diff."*

## 2. Cursor Rule
```bash
mkdir -p .cursor/rules
cp tryouts/cursor/rev_code.mdc .cursor/rules/rev_code.mdc
```

## 3. Standalone `SKILL.md` (Antigravity / Codex / Claude Code / Cursor)
- **Blind Code Reviewer**: [`skills/rev_code-SKILL.md`](skills/rev_code-SKILL.md)
- **Blind Academic Paper Referee**: [`skills/prof_paper-SKILL.md`](skills/prof_paper-SKILL.md)

## Ready for Multi-Agent Loops, Deterministic Gates & Background Growth?
Install `porg` and launch the 4-stage Mission Studio (auto-seeds all 3 starter personas on first run):
```bash
uv tool install git+https://github.com/shangliy/persona-org.git && porg up
```
