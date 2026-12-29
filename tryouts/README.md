# 10-Second Zero-Install Tryouts

Try `persona-org`'s blind critics directly inside **Claude Code**, **Cursor**, **Codex**, or **Antigravity** without installing Python packages or cloning this repo first. Every file here is generated via `porg people export --to <host>` and verified by the fail-closed privacy firewall.

## 1. Claude Code Subagent (Read-Only Blind Diff Reviewer)
```bash
mkdir -p .claude/agents && \
  curl -fsSL https://raw.githubusercontent.com/shangliy/persona-org/main/tryouts/claude/rev_code.md \
  -o .claude/agents/rev_code.md
```
Then ask Claude Code: *"Run the `rev_code` subagent to cold-audit my current git diff."*

## 2. Cursor Rule
```bash
mkdir -p .cursor/rules && \
  curl -fsSL https://raw.githubusercontent.com/shangliy/persona-org/main/tryouts/cursor/rev_code.mdc \
  -o .cursor/rules/rev_code.mdc
```

## 3. Standalone `SKILL.md` (Antigravity / Codex / Claude Code / Any Skill Host)

**Blind Code Reviewer (`rev_code`):**
```bash
mkdir -p .agents/skills/rev_code && \
  curl -fsSL https://raw.githubusercontent.com/shangliy/persona-org/main/tryouts/skills/rev_code-SKILL.md \
  -o .agents/skills/rev_code/SKILL.md
```

**Blind Academic Paper Referee (`prof_paper`):**
```bash
mkdir -p .agents/skills/prof_paper && \
  curl -fsSL https://raw.githubusercontent.com/shangliy/persona-org/main/tryouts/skills/prof_paper-SKILL.md \
  -o .agents/skills/prof_paper/SKILL.md
```

*(Already cloned this repo locally? You can also copy directly: `cp tryouts/claude/rev_code.md .claude/agents/rev_code.md`.)*

## Ready for Multi-Agent Loops, Deterministic `Gate(...)` & Auto-Evolution?
Give this to your coding agent:
> Install `persona-org` and set up this project. Follow the instructions at `https://raw.githubusercontent.com/shangliy/persona-org/main/INSTALL.md`

Or install manually in one line:
```bash
uv tool install git+https://github.com/shangliy/persona-org.git && porg up
```
