# `persona-org` Multi-Domain Showcase Suite

One runtime, one ~25-line Python DSL (`org.py`), **four completely different real-world domains** — runnable offline in under 5 seconds with zero API keys, or with any live LLM (`claude`, `codex`, `gemini`, `openai`, `anthropic`).

## Run All 4 Showcases in 1 Command (Zero API Keys Required)
```bash
python3 examples/showcase/run_showcase.py
```

## Included Showcases

| Folder | Domain | Core `persona-org` Advantage Demonstrated |
| :--- | :--- | :--- |
| [`01-security-pr-audit/`](01-security-pr-audit/) | Software Security & Code Review | Physical blind isolation (`blind_hidden=True`) + deterministic `pytest` `Gate(...)` catching a silent default-allow fallback, missing token expiry check, and timing-unsafe signature compare |
| [`02-paper-claim-forensics/`](02-paper-claim-forensics/) | Academic Paper Auditing | Static-checked `Parallel(...)` dual blind review + deterministic claim-to-log forensics `Gate(...)` catching exaggerated abstract deltas (`+8.4%` vs `+1.2%`), overlapping 95% CIs, and `TODO` placeholders |
| [`03-gtm-launch-copy/`](03-gtm-launch-copy/) | Developer GTM & Launch Copy | Blind `skeptical_buyer` + deterministic anti-slop `Gate(...)` stripping AI hype clichés, overlong emoji Show HN titles, and `example.com` placeholders |
| [`04-growth-and-erc-receipt/`](04-growth-and-erc-receipt/) | Longitudinal Growth & Verifiable Receipts | Background `GrowthDirector` attributing a real-world failure `Outcome` into a searchable FTS5 `anti_pattern` card on `rev_code`, plus Privacy Firewall + offline-verifiable `ERC-8434` AID & `ERC-8414` Merkle task receipt |

## Run Any Showcase Live With Your Own LLM
```bash
# Example: compile Showcase 01 into a working directory and launch the live Mission Studio UI
porg new --from examples/showcase/01-security-pr-audit/org.py --dest ./my-sec-audit
cp -r examples/showcase/01-security-pr-audit/app examples/showcase/01-security-pr-audit/tests ./my-sec-audit/
porg up --dir ./my-sec-audit --web
```
