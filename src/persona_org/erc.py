"""Zero-dependency ERC Phase 1 Adapters (ERC-8434 AID, ERC-8338 Assets, ERC-8419 KYA, ERC-8414/8471 Task Receipts).

Design principles:
  1. Zero blockchain / wallet / RPC dependency in the core runtime: emits deterministic,
     content-addressed JSON artifacts that work 100% offline today and anchor cleanly onto
     Ethereum / L2 registries and escrow contracts later.
  2. Fail-closed privacy by default (`public=True`): every exported AID and Task Receipt
     passes through the `portable.py` Privacy Firewall, stripping private mounts, card
     `project_origin`, raw project histories, and host paths while preserving verifiable
     reputation commitments (ERC-8419) and dual skill digests (ERC-8338).
  3. Tamper-evident verification: `verify_erc8434_aid` and `verify_erc8414_task_receipt`
     recompute canonical SHA-256 digests and Merkle-style evidence roots offline.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any

import yaml

from .growth import read_outcomes
from .people import PersonRuntime
from .portable import (
    BUNDLE_SCHEMA_VERSION,
    BundleVerificationError,
    _BLIND_PERSONAS,
    _sanitize_calibration,
    _scan_text_safety,
    build_person_bundle_files,
    load_privacy_denylist,
)
from .spec import canonical_sha256

ERC_AID_SCHEMA_VERSION = "persona-org/erc-8434-aid/v1"
ERC_RECEIPT_SCHEMA_VERSION = "persona-org/erc-8414-receipt/v1"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _merkle_root(digests: list[str]) -> str:
    """Compute a deterministic binary SHA-256 Merkle root over hex digests."""
    if not digests:
        return hashlib.sha256(b"").hexdigest()
    level = [str(d).strip().lower() for d in digests]
    while len(level) > 1:
        nxt: list[str] = []
        for i in range(0, len(level), 2):
            left = level[i]
            right = level[i + 1] if i + 1 < len(level) else left
            nxt.append(hashlib.sha256(f"{left}:{right}".encode("utf-8")).hexdigest())
        level = nxt
    return level[0]


def export_erc8434_aid(
    rt: PersonRuntime,
    *,
    public: bool = True,
    workspace_root: Path | None = None,
    extra_skill_dirs: list[Path] | None = None,
    endpoint_url: str = "",
    commitment_salt: str = "",
    denylist: list[str] | tuple[str, ...] | None = None,
    denylist_path: Path | None = None,
) -> dict[str, Any]:
    """Export a Person as a verifiable ERC-8434 AID profile + ERC-8338 skill assets + ERC-8419 KYA commitment."""
    denylist_terms = (
        load_privacy_denylist(denylist=denylist, denylist_path=denylist_path) if public else []
    )
    _, manifest, missing_skills = build_person_bundle_files(
        rt,
        public=public,
        include_skills=True,
        workspace_root=workspace_root,
        extra_skill_dirs=extra_skill_dirs,
        denylist=denylist,
        denylist_path=denylist_path,
    )
    cal, sanitized_cal = _sanitize_calibration(rt, public=public)
    steps = int(cal.get("total_steps") or 0)
    vfail = int(cal.get("validator_failures") or 0)
    vpass_rate = round((steps - vfail) / steps, 4) if steps > 0 else 1.0
    is_blind = rt.spec.persona in _BLIND_PERSONAS

    erc8338_skills = [
        {
            "standard": "ERC-8338",
            "asset_type": "skill-package",
            "name": sk["name"],
            "md_sha256": sk["md_sha256"],
            "package_sha256": sk["package_sha256"],
            "files_count": len(sk.get("files") or []),
        }
        for sk in (manifest.get("skills") or [])
    ]

    trial_balance = {
        "standard": "ERC-8548",
        "total_steps": steps,
        "projects_count": int(cal.get("projects_count") if "projects_count" in cal else len(cal.get("projects_worked") or [])),
        "validator_pass_rate": vpass_rate,
        "validator_failures": vfail,
        "prose_only_rebuttals": int(cal.get("prose_only_rebuttals") or 0),
        "human_approvals": int(cal.get("human_approvals") or 0),
        "human_overrides": int(cal.get("human_overrides") or 0),
        "total_cost_usd": round(float(cal.get("total_cost_usd") or 0.0), 6),
        "total_tokens": int(cal.get("total_tokens") or 0),
        "verdict_counts": dict(cal.get("verdict_counts") or {}),
    }

    salt_sha = _sha256_text(commitment_salt) if commitment_salt else None
    kya_commit_input = {
        "person_id": rt.spec.person_id,
        "persona": rt.spec.persona,
        "bundle_sha256": manifest["bundle_sha256"],
        "trial_balance": trial_balance,
        "salt_sha256": salt_sha,
    }
    kya_commitment = canonical_sha256(kya_commit_input)

    core_payload: dict[str, Any] = {
        "schema_version": ERC_AID_SCHEMA_VERSION,
        "erc_standards": ["ERC-8434", "ERC-8338", "ERC-8419", "ERC-8548"],
        "generated_at": _now_iso(),
        "aid": {
            "person_id": rt.spec.person_id,
            "display_name": rt.spec.display_name,
            "persona": rt.spec.persona,
            "is_blind_critic": is_blind,
            "status": rt.spec.status,
            "traits": list(rt.spec.traits),
            "endpoint_url": endpoint_url or f"https://example.invalid/people/{rt.spec.person_id}",
            "identity": manifest.get("identity"),
        },
        "erc8338_assets": {
            "bundle_schema": BUNDLE_SCHEMA_VERSION,
            "visibility": manifest["visibility"],
            "person_sha256": manifest["person_sha256"],
            "bundle_sha256": manifest["bundle_sha256"],
            "active_cards_count": len(manifest.get("cards") or []),
            "skills": erc8338_skills,
        },
        "erc8419_kya": {
            "mode": "hash-commitment-v1",
            "private_pool_exposed": False if public else True,
            "private_history_redacted": bool(sanitized_cal),
            "reputation_commitment_sha256": kya_commitment,
            "salted": bool(commitment_salt),
            "redacted": manifest.get("redacted") or {},
        },
        "erc8548_trial_balance": trial_balance,
    }

    aid_sha256 = canonical_sha256(core_payload)
    full_payload = {
        **core_payload,
        "integrity": {
            "algorithm": "sha256",
            "aid_sha256": aid_sha256,
        },
    }
    content = json.dumps(full_payload, indent=2, ensure_ascii=False) + "\n"

    if public:
        errs = _scan_text_safety(
            "export:erc8434",
            content,
            check_suspicious=False,
            check_privacy=True,
            denylist_terms=denylist_terms,
        )
        if errs:
            raise BundleVerificationError("; ".join(errs))

    return {
        "status": "exported",
        "person_id": rt.spec.person_id,
        "target": "erc8434",
        "visibility": "public" if public else "private",
        "suggested_filename": f"{rt.spec.person_id}.erc8434.json",
        "bundle_sha256": manifest["bundle_sha256"],
        "aid_sha256": aid_sha256,
        "cards_included": len(manifest.get("cards") or []),
        "omitted_private_cards": int((manifest.get("redacted") or {}).get("omitted_private_cards") or 0),
        "omitted_inactive_cards": int((manifest.get("redacted") or {}).get("omitted_inactive_cards") or 0),
        "missing_skills": missing_skills,
        "bytes": len(content.encode("utf-8")),
        "payload": full_payload,
        "content": content,
    }


def _load_json_payload(payload_or_path: dict[str, Any] | Path | str) -> dict[str, Any]:
    if isinstance(payload_or_path, dict):
        return payload_or_path
    src = Path(payload_or_path).expanduser().resolve()
    if not src.is_file() or src.is_symlink():
        raise BundleVerificationError(f"ERC artifact file not found or invalid: {src}")
    data = json.loads(src.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise BundleVerificationError(f"ERC artifact must be a JSON object: {src}")
    return data


def verify_erc8434_aid(payload_or_path: dict[str, Any] | Path | str) -> dict[str, Any]:
    """Deterministically verify an ERC-8434 AID JSON artifact's schema, KYA commitment, and integrity digest."""
    errors: list[str] = []
    try:
        doc = _load_json_payload(payload_or_path)
    except Exception as exc:
        return {"ok": False, "schema_version": None, "person_id": None, "aid_sha256": None, "errors": [str(exc)]}

    if doc.get("schema_version") != ERC_AID_SCHEMA_VERSION:
        errors.append(
            f"Unsupported schema_version {doc.get('schema_version')!r} (expected {ERC_AID_SCHEMA_VERSION!r})"
        )

    aid = doc.get("aid") if isinstance(doc.get("aid"), dict) else {}
    assets = doc.get("erc8338_assets") if isinstance(doc.get("erc8338_assets"), dict) else {}
    kya = doc.get("erc8419_kya") if isinstance(doc.get("erc8419_kya"), dict) else {}
    tb = doc.get("erc8548_trial_balance") if isinstance(doc.get("erc8548_trial_balance"), dict) else {}
    integ = doc.get("integrity") if isinstance(doc.get("integrity"), dict) else {}

    pid = str(aid.get("person_id") or "").strip()
    if not pid:
        errors.append("Missing aid.person_id")
    if not assets.get("bundle_sha256"):
        errors.append("Missing erc8338_assets.bundle_sha256")
    if not kya.get("reputation_commitment_sha256"):
        errors.append("Missing erc8419_kya.reputation_commitment_sha256")

    # Verify unsalted KYA commitment directly when salted=False
    if kya and not kya.get("salted") and pid and assets.get("bundle_sha256") and tb:
        expected_kya = canonical_sha256(
            {
                "person_id": pid,
                "persona": aid.get("persona"),
                "bundle_sha256": assets.get("bundle_sha256"),
                "trial_balance": tb,
                "salt_sha256": None,
            }
        )
        if kya.get("reputation_commitment_sha256") != expected_kya:
            errors.append("ERC-8419 reputation_commitment_sha256 mismatch (tampered trial balance or bundle_sha256)")

    core_without_integrity = {k: v for k, v in doc.items() if k != "integrity"}
    recomputed_sha = canonical_sha256(core_without_integrity)
    declared_sha = str(integ.get("aid_sha256") or "")
    if not declared_sha:
        errors.append("Missing integrity.aid_sha256")
    elif declared_sha != recomputed_sha:
        errors.append(
            f"integrity.aid_sha256 mismatch: expected {declared_sha[:12]}..., got {recomputed_sha[:12]}..."
        )

    return {
        "ok": len(errors) == 0,
        "schema_version": doc.get("schema_version"),
        "person_id": pid or None,
        "bundle_sha256": assets.get("bundle_sha256"),
        "aid_sha256": recomputed_sha,
        "errors": errors,
    }


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file() or path.is_symlink():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                out.append(obj)
        except Exception:
            continue
    return out


def build_erc8414_task_receipt(
    workspace_root: Path,
    *,
    task_id: str = "",
    reward_hint: str = "",
    public: bool = True,
    denylist: list[str] | tuple[str, ...] | None = None,
    denylist_path: Path | None = None,
) -> dict[str, Any]:
    """Build a verifiable ERC-8414 Task Completion + ERC-8471 Dispute Evidence Receipt from a workspace."""
    root = Path(workspace_root).expanduser().resolve()
    proj_file = root / "PROJECT.yaml"
    if not proj_file.is_file():
        raise FileNotFoundError(f"Missing PROJECT.yaml in workspace: {root}")

    denylist_terms = (
        load_privacy_denylist(denylist=denylist, denylist_path=denylist_path) if public else []
    )

    proj = yaml.safe_load(proj_file.read_text(encoding="utf-8")) or {}
    if not isinstance(proj, dict):
        proj = {}
    project_id = str(proj.get("project_id") or root.name)
    goal_obj = proj.get("goal") if isinstance(proj.get("goal"), dict) else {}
    goal_statement = str(goal_obj.get("statement") or proj.get("name") or project_id)
    criteria = [str(c).strip() for c in (goal_obj.get("acceptance_criteria") or []) if str(c).strip()]

    org_py = root / "org.py"
    org_sha256 = _sha256_text(org_py.read_text(encoding="utf-8")) if org_py.is_file() else None

    decisions = _read_jsonl(root / ".team" / "decisions.jsonl")
    outcomes = read_outcomes(root)

    gate_records: list[dict[str, Any]] = []
    blind_reviews: list[dict[str, Any]] = []
    participants: dict[str, dict[str, Any]] = {}
    total_cost_usd = 0.0
    total_tokens = 0
    evidence_digests: list[str] = []

    if org_sha256:
        evidence_digests.append(org_sha256)

    for idx, dec in enumerate(decisions):
        dec_id = str(dec.get("decision_id") or f"dec-{idx + 1}")
        persona = str(dec.get("persona") or "")
        person_id = str(dec.get("person_id") or "")
        protocol = str(dec.get("protocol") or "").upper()
        verdict = str(dec.get("verdict") or "")
        usage = dec.get("usage") if isinstance(dec.get("usage"), dict) else {}
        cost = float(dec.get("cost_usd") or usage.get("cost_usd") or 0.0)
        toks = int(dec.get("total_tokens") or usage.get("total_tokens") or 0)
        total_cost_usd += cost
        total_tokens += toks

        key = person_id or persona or "unknown"
        if key != "unknown":
            entry = participants.setdefault(
                key,
                {"person_id": person_id or None, "persona": persona or None, "steps": 0, "cost_usd": 0.0},
            )
            entry["steps"] += 1
            entry["cost_usd"] = round(entry["cost_usd"] + cost, 6)

        dec_digest = canonical_sha256(
            {
                "decision_id": dec_id,
                "persona": persona,
                "person_id": person_id,
                "protocol": protocol,
                "verdict": verdict,
                "validator_ok": bool(dec.get("validator_ok", True)),
            }
        )
        evidence_digests.append(dec_digest)

        if protocol == "GATE" or dec.get("gate_name"):
            gate_records.append(
                {
                    "decision_id": dec_id,
                    "gate_name": str(dec.get("gate_name") or persona or "gate"),
                    "verdict": verdict,
                    "passed": verdict.upper() in ("PASS", "GATE_PASS", "APPROVE"),
                    "digest_sha256": dec_digest,
                }
            )
        elif protocol == "BLIND_REVIEW" or persona in _BLIND_PERSONAS:
            blind_reviews.append(
                {
                    "decision_id": dec_id,
                    "critic_persona": persona,
                    "critic_person_id": person_id or None,
                    "verdict": verdict,
                    "validator_ok": bool(dec.get("validator_ok", True)),
                    "digest_sha256": dec_digest,
                }
            )

    outcome_summaries: list[dict[str, Any]] = []
    for o in outcomes:
        osummary = {
            "outcome_id": str(o.get("outcome_id") or ""),
            "result": str(o.get("result") or ""),
            "source": str(o.get("source") or "operator"),
            "summary": str(o.get("summary") or ""),
            "missed_count": len(o.get("missed_issues") or []),
            "false_positive_count": len(o.get("false_positives") or []),
            "created_at": str(o.get("created_at") or ""),
        }
        odigest = canonical_sha256(osummary)
        osummary["digest_sha256"] = odigest
        evidence_digests.append(odigest)
        outcome_summaries.append(osummary)

    gates_passed = sum(1 for g in gate_records if g["passed"])
    gates_failed = len(gate_records) - gates_passed
    blind_approved = sum(1 for b in blind_reviews if b["verdict"].upper().startswith("APPROVE"))
    latest_outcome = outcome_summaries[-1]["result"] if outcome_summaries else None

    if latest_outcome == "fail" or gates_failed > 0:
        task_status = "DISPUTED_OR_FAILED"
    elif latest_outcome == "pass" or (gates_passed > 0 and blind_approved > 0):
        task_status = "VERIFIED_COMPLETE"
    elif decisions:
        task_status = "IN_PROGRESS"
    else:
        task_status = "PENDING"

    evidence_root = _merkle_root(evidence_digests)

    core_payload: dict[str, Any] = {
        "schema_version": ERC_RECEIPT_SCHEMA_VERSION,
        "erc_standards": ["ERC-8414", "ERC-8471", "ERC-8548"],
        "generated_at": _now_iso(),
        "task": {
            "task_id": task_id or f"{project_id}:{_sha256_text(goal_statement)[:10]}",
            "project_id": project_id,
            "domain": str(proj.get("domain") or "general"),
            "goal_sha256": _sha256_text(goal_statement),
            "goal_statement": goal_statement,
            "acceptance_criteria_count": len(criteria),
            "status": task_status,
            "reward_hint": reward_hint or None,
            "org_sha256": org_sha256,
        },
        "participants": sorted(participants.values(), key=lambda x: str(x.get("person_id") or x.get("persona") or "")),
        "erc8471_dispute_evidence": {
            "evidence_count": len(evidence_digests),
            "evidence_merkle_root": evidence_root,
            "evidence_digests": evidence_digests,
            "gates_total": len(gate_records),
            "gates_passed": gates_passed,
            "gates_failed": gates_failed,
            "gate_executions": gate_records,
            "blind_reviews": blind_reviews,
            "real_world_outcomes": outcome_summaries,
        },
        "erc8548_trial_balance": {
            "total_decisions": len(decisions),
            "total_cost_usd": round(total_cost_usd, 6),
            "total_tokens": total_tokens,
        },
    }

    receipt_sha256 = canonical_sha256(core_payload)
    full_payload = {
        **core_payload,
        "integrity": {
            "algorithm": "sha256",
            "receipt_sha256": receipt_sha256,
        },
    }
    content = json.dumps(full_payload, indent=2, ensure_ascii=False) + "\n"

    if public:
        errs = _scan_text_safety(
            "erc8414:receipt",
            content,
            check_suspicious=False,
            check_privacy=True,
            denylist_terms=denylist_terms,
        )
        if errs:
            raise BundleVerificationError("; ".join(errs))

    return {
        "status": "receipt_generated",
        "task_id": core_payload["task"]["task_id"],
        "task_status": task_status,
        "evidence_merkle_root": evidence_root,
        "receipt_sha256": receipt_sha256,
        "payload": full_payload,
        "content": content,
    }


def verify_erc8414_task_receipt(receipt_or_path: dict[str, Any] | Path | str) -> dict[str, Any]:
    """Deterministically verify an ERC-8414/8471 Task Completion Receipt's Merkle root and SHA-256 digest."""
    errors: list[str] = []
    try:
        doc = _load_json_payload(receipt_or_path)
    except Exception as exc:
        return {"ok": False, "task_id": None, "receipt_sha256": None, "errors": [str(exc)]}

    if doc.get("schema_version") != ERC_RECEIPT_SCHEMA_VERSION:
        errors.append(
            f"Unsupported schema_version {doc.get('schema_version')!r} (expected {ERC_RECEIPT_SCHEMA_VERSION!r})"
        )

    task = doc.get("task") if isinstance(doc.get("task"), dict) else {}
    ev = doc.get("erc8471_dispute_evidence") if isinstance(doc.get("erc8471_dispute_evidence"), dict) else {}
    integ = doc.get("integrity") if isinstance(doc.get("integrity"), dict) else {}

    digests = ev.get("evidence_digests")
    if not isinstance(digests, list):
        errors.append("Missing erc8471_dispute_evidence.evidence_digests list")
        digests = []
    else:
        expected_root = _merkle_root([str(d) for d in digests])
        if ev.get("evidence_merkle_root") != expected_root:
            errors.append(
                f"evidence_merkle_root mismatch: expected {expected_root[:12]}..., got {str(ev.get('evidence_merkle_root') or '')[:12]}..."
            )
        if ev.get("evidence_count") != len(digests):
            errors.append("evidence_count does not match len(evidence_digests)")

    core_without_integrity = {k: v for k, v in doc.items() if k != "integrity"}
    recomputed_sha = canonical_sha256(core_without_integrity)
    declared_sha = str(integ.get("receipt_sha256") or "")
    if not declared_sha:
        errors.append("Missing integrity.receipt_sha256")
    elif declared_sha != recomputed_sha:
        errors.append(
            f"integrity.receipt_sha256 mismatch: expected {declared_sha[:12]}..., got {recomputed_sha[:12]}..."
        )

    return {
        "ok": len(errors) == 0,
        "schema_version": doc.get("schema_version"),
        "task_id": task.get("task_id"),
        "task_status": task.get("status"),
        "evidence_merkle_root": ev.get("evidence_merkle_root"),
        "receipt_sha256": recomputed_sha,
        "errors": errors,
    }
