"""Portable Person Bundle (MANIFEST.json + SHA-256), multi-host export, and pull/install engine.

Design goals:
  1. Protocol-agnostic core: a Person is a self-contained, content-addressed file bundle
     (PERSON.yaml + active cards + referenced SKILL.md packages + calibration + MANIFEST.json)
     that stays portable across local hosts, HTTP/A2A networks, and future on-chain adapters.
  2. Public/Private separation by default: packing/exporting in public mode strips local
     `knowledge_mounts`, non-general (`general: false`) cards, inactive cards, and raw
     project histories while preserving aggregate calibration stats and skill integrity hashes.
  3. Zero-friction adoption: export any Person to standalone `SKILL.md`, Claude Code subagent,
     Cursor `.mdc` rule, A2A `agent.json`, or plain System Prompt — usable even without `porg`.
  4. Fail-closed supply chain: every bundle verifies relative POSIX paths, symlink bans,
     file-level SHA-256 digests, ERC-8338-style dual skill hashes (`md_sha256` + `package_sha256`),
     literal-secret scans, and suspicious command/injection checks before installation.
"""

from __future__ import annotations

from dataclasses import replace as dc_replace
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
from typing import Any
import urllib.parse
import urllib.request

import yaml

from .people import (
    PeopleRegistry,
    PersonCard,
    PersonRuntime,
    _PERSON_ID_RE,
    _serialize_card,
    load_person,
)
from .skills_engine import SkillDoc, default_org_skills_dir, discover_skills
from .spec import canonical_sha256, check_answer_guard

BUNDLE_SCHEMA_VERSION = "persona-org/person-bundle/v1"
EXPORT_TARGETS = ("prompt", "skill", "claude", "cursor", "a2a", "erc8434")
MAX_REMOTE_BUNDLE_BYTES = 10 * 1024 * 1024  # 10 MiB hard cap

_FORBIDDEN_SKILL_EXTS = frozenset({".sh", ".py", ".js", ".cjs", ".mjs", ".exe", ".bin", ".so", ".dylib"})
_SUSPICIOUS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"curl\s+.*\|\s*(?:sh|bash)", re.I),
    re.compile(r"wget\s+.*\|\s*(?:sh|bash)", re.I),
    re.compile(r"base64\s+(?:-d|--decode)", re.I),
    re.compile(r"chmod\s+\+x", re.I),
    re.compile(r"~/\.ssh", re.I),
    re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions", re.I),
)
_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("openai-key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("github-token", re.compile(r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)
_PRIVACY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("host-unix-path", re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+(?:/[^\s\"'`)>]+)?")),
    ("host-win-path", re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+(?:\\[^\s\"'`)>]+)?")),
    ("email-address", re.compile(r"\b[A-Za-z0-9._%+-]+@(?!example\.(?:com|org|net|invalid)\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
)
_PRIVACY_PLACEHOLDER_RE = re.compile(
    r"(?:(?:/(?:home|Users)|[A-Za-z]:\\Users)[/\\](?:user|username|alice|bob|dev|example|runner|ubuntu)\b|<[^>]+>|placeholder|example\.)",
    re.I,
)
_PLACEHOLDER_HINT_RE = re.compile(
    r"(?:redacted|example|placeholder|dummy|fake|your[_-]|xxx+|user:pass|<[^>]+>|\$\{)", re.I
)
_BLIND_PERSONAS = frozenset(
    {
        "blind_reviewer",
        "reviewer",
        "reader_critic",
        "referee",
        "cold_audience",
        "skeptical_buyer",
        "benchmark_critic",
        "dx_product_critic",
    }
)
_GITHUB_REF_RE = re.compile(
    r"^github:(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+)/(?P<person_id>[a-z][a-z0-9_-]*)(?:@(?P<ref>[A-Za-z0-9._/-]+))?$"
)


class BundleVerificationError(ValueError):
    """Raised when a Person Bundle fails integrity, path, privacy, or supply-chain verification."""


def default_privacy_denylist_path() -> Path:
    """Default optional privacy denylist file (`$PERSONA_ORG_HOME/privacy_denylist.txt` or `~/.persona-org/privacy_denylist.txt`)."""
    base = os.environ.get("PERSONA_ORG_HOME")
    if base:
        return Path(base).expanduser().resolve() / "privacy_denylist.txt"
    return (Path.home() / ".persona-org" / "privacy_denylist.txt").expanduser().resolve()


def _read_denylist_file(path: Path, seen: set[str], out: list[str]) -> None:
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        key = line.lower()
        if key not in seen:
            seen.add(key)
            out.append(line)


def load_privacy_denylist(
    *,
    denylist: list[str] | tuple[str, ...] | None = None,
    denylist_path: Path | None = None,
) -> list[str]:
    """Load case-insensitive forbidden privacy tokens from default/explicit denylist files and list."""
    terms: list[str] = []
    seen: set[str] = set()
    default_path = default_privacy_denylist_path()
    if default_path.is_file() and not default_path.is_symlink():
        _read_denylist_file(default_path, seen, terms)
    if denylist_path is not None:
        explicit_path = Path(denylist_path).expanduser().resolve()
        if not explicit_path.is_file() or explicit_path.is_symlink():
            raise BundleVerificationError(f"Privacy denylist file not found or invalid: {explicit_path}")
        if explicit_path != default_path:
            _read_denylist_file(explicit_path, seen, terms)
    for item in denylist or ():
        s = str(item).strip()
        if s and s.lower() not in seen:
            seen.add(s.lower())
            terms.append(s)
    return terms


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _bytes_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_rel_posix_path(rel: str) -> None:
    """Enforce strict relative POSIX path rules (no leading /, no \\, no empty or . / .. segments)."""
    if not rel or rel.startswith("/") or "\\" in rel:
        raise BundleVerificationError(f"Illegal bundle path (must be relative POSIX): {rel!r}")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise BundleVerificationError(f"Illegal bundle path segment in {rel!r}")


def _find_secret_hits(text: str) -> list[str]:
    hits: list[str] = []
    for lineno, line in enumerate((text or "").splitlines(), start=1):
        for label, rx in _SECRET_PATTERNS:
            for m in rx.finditer(line):
                if _PLACEHOLDER_HINT_RE.search(m.group(0)):
                    continue
                hits.append(f"L{lineno}:{label}")
    return hits


def _scan_privacy_leaks(rel_path: str, text: str, *, denylist_terms: list[str] | None = None) -> list[str]:
    """Fail-closed scanner for host absolute paths, email addresses, and user privacy denylist terms."""
    errs: list[str] = []
    for lineno, line in enumerate((text or "").splitlines(), start=1):
        for label, rx in _PRIVACY_PATTERNS:
            for m in rx.finditer(line):
                tok = m.group(0)
                if _PRIVACY_PLACEHOLDER_RE.search(tok):
                    continue
                errs.append(f"Privacy firewall blocked {label} in {rel_path} (L{lineno})")
        low = line.lower()
        for term in denylist_terms or ():
            if term.lower() in low:
                errs.append(f"Privacy firewall blocked denylisted term in {rel_path} (L{lineno})")
    return errs


def _scan_text_safety(
    rel_path: str,
    text: str,
    *,
    check_suspicious: bool = False,
    check_privacy: bool = False,
    denylist_terms: list[str] | None = None,
) -> list[str]:
    errs: list[str] = []
    shits = _find_secret_hits(text)
    if shits:
        errs.append(f"Secret pattern detected in {rel_path}: {', '.join(shits)}")
    if check_suspicious:
        for rx in _SUSPICIOUS_PATTERNS:
            if rx.search(text):
                errs.append(f"Suspicious supply-chain pattern ({rx.pattern}) in {rel_path}")
    if check_privacy:
        errs.extend(_scan_privacy_leaks(rel_path, text, denylist_terms=denylist_terms))
    return errs


def compute_skill_digests(skill_dir: Path) -> dict[str, Any]:
    """Compute ERC-8338-style dual hashes (`md_sha256` + deterministic `package_sha256`) for a skill dir."""
    sdir = skill_dir.resolve()
    sk_file = sdir / "SKILL.md"
    if not sk_file.is_file() or sk_file.is_symlink():
        raise BundleVerificationError(f"Missing or symlink SKILL.md in {sdir}")
    md_sha = _bytes_sha256(sk_file.read_bytes())
    file_hashes: dict[str, str] = {}
    for f in sorted(sdir.rglob("*")):
        if f.is_symlink():
            raise BundleVerificationError(f"Symlink forbidden inside skill directory: {f}")
        if not f.is_file():
            continue
        rel = f.relative_to(sdir).as_posix()
        _validate_rel_posix_path(rel)
        file_hashes[rel] = _bytes_sha256(f.read_bytes())
    pkg_sha = canonical_sha256(file_hashes)
    return {
        "name": sdir.name,
        "md_sha256": md_sha,
        "package_sha256": pkg_sha,
        "files": file_hashes,
    }


def _resolve_person_skills(
    rt: PersonRuntime,
    *,
    workspace_root: Path | None = None,
    extra_skill_dirs: list[Path] | None = None,
) -> tuple[dict[str, SkillDoc], list[str]]:
    """Find SkillDoc entries for all skills equipped on `rt`, prioritizing sibling pool skills/."""
    extra = list(extra_skill_dirs or ())
    # If person lives inside `<pool>/people/<pid>`, automatically search `<pool>/skills/` first
    sibling_skills = rt.spec.root_dir.parent.parent / "skills"
    if sibling_skills.is_dir():
        extra.insert(0, sibling_skills)
    discovered = discover_skills(workspace_root, extra_dirs=extra)
    resolved: dict[str, SkillDoc] = {}
    missing: list[str] = []
    for sk_name in rt.spec.skills:
        doc = discovered.get(sk_name)
        if doc is None:
            missing.append(sk_name)
        else:
            resolved[sk_name] = doc
    return resolved, missing


def _sanitize_person_yaml(rt: PersonRuntime, *, public: bool) -> tuple[dict[str, Any], int]:
    """Produce a clean PERSON.yaml payload, stripping local knowledge_mounts in public mode."""
    raw_doc = yaml.safe_load(rt.spec.source_path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw_doc, dict):
        raw_doc = {}
    mounts = list(rt.spec.knowledge_mounts)
    stripped_mounts = 0
    if public:
        stripped_mounts = len(mounts)
        mounts = []

    doc: dict[str, Any] = {
        "schema_version": 1,
        "person_id": rt.spec.person_id,
        "display_name": rt.spec.display_name,
        "persona": rt.spec.persona,
        "status": rt.spec.status,
        "model_binding": {
            "provider": rt.spec.model_binding.get("provider"),
            "model": rt.spec.model_binding.get("model"),
        },
        "traits": list(rt.spec.traits),
        "skills": list(rt.spec.skills),
        "knowledge_mounts": mounts,
        "created_at": rt.spec.created_at,
        "updated_at": rt.spec.updated_at,
    }
    if isinstance(raw_doc.get("identity"), dict):
        # Preserve portable public identity metadata (e.g., did, public_key), never private keys
        pub_id = {
            k: v
            for k, v in raw_doc["identity"].items()
            if k in ("did", "public_key", "algorithm", "handle", "homepage")
        }
        if pub_id:
            doc["identity"] = pub_id
    return doc, stripped_mounts


def _sanitize_calibration(rt: PersonRuntime, *, public: bool) -> tuple[dict[str, Any], bool]:
    """Return full calibration (private) or aggregate-only calibration (public, no project/history leaks)."""
    cal = rt.load_calibration()
    if not public:
        return cal, False
    summary_only = {
        "schema_version": int(cal.get("schema_version") or 1),
        "person_id": rt.spec.person_id,
        "persona": rt.spec.persona,
        "total_steps": int(cal.get("total_steps") or 0),
        "projects_count": len(cal.get("projects_worked") or []),
        "projects_worked": [],
        "total_cost_usd": float(cal.get("total_cost_usd") or 0.0),
        "total_tokens": int(cal.get("total_tokens") or 0),
        "verdict_counts": dict(cal.get("verdict_counts") or {}),
        "validator_failures": int(cal.get("validator_failures") or 0),
        "prose_only_rebuttals": int(cal.get("prose_only_rebuttals") or 0),
        "human_approvals": int(cal.get("human_approvals") or 0),
        "human_overrides": int(cal.get("human_overrides") or 0),
        "recent_history": [],
        "updated_at": str(cal.get("updated_at") or rt.spec.updated_at or ""),
    }
    return summary_only, True


def _select_bundle_cards(rt: PersonRuntime, *, public: bool) -> tuple[list[PersonCard], int, int]:
    """Select cards for bundling; returns `(selected, omitted_private, omitted_inactive)`."""
    all_cards = rt.list_cards(include_inactive=True)
    selected: list[PersonCard] = []
    omitted_private = 0
    omitted_inactive = 0
    for c in all_cards:
        if c.status != "active":
            omitted_inactive += 1
            continue
        if public and not c.general:
            omitted_private += 1
            continue
        selected.append(c)
    # Deterministic ordering: highest net utility first, then id
    selected.sort(key=lambda c: (-(c.helpful - c.unhelpful), -c.uses, c.id))
    return selected, omitted_private, omitted_inactive


def build_person_bundle_files(
    rt: PersonRuntime,
    *,
    public: bool = True,
    include_skills: bool = True,
    workspace_root: Path | None = None,
    extra_skill_dirs: list[Path] | None = None,
    allow_skill_scripts: bool = False,
    denylist: list[str] | tuple[str, ...] | None = None,
    denylist_path: Path | None = None,
) -> tuple[dict[str, bytes], dict[str, Any], list[str]]:
    """Build in-memory deterministic bundle file map + MANIFEST dict (does not mutate disk)."""
    denylist_terms = (
        load_privacy_denylist(denylist=denylist, denylist_path=denylist_path) if public else []
    )

    files_bytes: dict[str, bytes] = {}
    person_doc, stripped_mounts = _sanitize_person_yaml(rt, public=public)
    person_yaml_text = yaml.safe_dump(person_doc, sort_keys=False, allow_unicode=True)
    if public:
        errs = _scan_text_safety(
            "PERSON.yaml",
            person_yaml_text,
            check_suspicious=False,
            check_privacy=True,
            denylist_terms=denylist_terms,
        )
        if errs:
            raise BundleVerificationError("; ".join(errs))
    files_bytes["PERSON.yaml"] = person_yaml_text.encode("utf-8")

    cal_doc, sanitized_cal = _sanitize_calibration(rt, public=public)
    cal_json_text = json.dumps(cal_doc, indent=2, ensure_ascii=False) + "\n"
    if public:
        errs = _scan_text_safety(
            "calibration.json",
            cal_json_text,
            check_suspicious=False,
            check_privacy=True,
            denylist_terms=denylist_terms,
        )
        if errs:
            raise BundleVerificationError("; ".join(errs))
    files_bytes["calibration.json"] = cal_json_text.encode("utf-8")

    selected_cards, omitted_private, omitted_inactive = _select_bundle_cards(rt, public=public)
    manifest_cards: list[dict[str, Any]] = []
    stripped_project_origins = 0
    for card in sorted(selected_cards, key=lambda c: c.id):
        rel = f"cards/{card.id}.md"
        _validate_rel_posix_path(rel)
        card_src = rt.cards_dir / f"{card.id}.md"
        if public and card.project_origin:
            stripped_project_origins += 1
            cbytes = _serialize_card(dc_replace(card, project_origin="")).encode("utf-8")
        elif card_src.is_file() and not card_src.is_symlink():
            cbytes = card_src.read_bytes()
        else:
            cbytes = _serialize_card(card).encode("utf-8")
        if public:
            ctext = cbytes.decode("utf-8", errors="replace")
            errs = _scan_text_safety(
                rel,
                ctext,
                check_suspicious=False,
                check_privacy=True,
                denylist_terms=denylist_terms,
            )
            if errs:
                raise BundleVerificationError("; ".join(errs))
        files_bytes[rel] = cbytes
        manifest_cards.append({"id": card.id, "path": rel, "sha256": _bytes_sha256(cbytes)})

    manifest_skills: list[dict[str, Any]] = []
    missing_skills: list[str] = []
    if include_skills and rt.spec.skills:
        resolved, missing_skills = _resolve_person_skills(
            rt, workspace_root=workspace_root, extra_skill_dirs=extra_skill_dirs
        )
        for sk_name in sorted(resolved.keys()):
            doc = resolved[sk_name]
            sdir = doc.path.parent.resolve()
            sk_dir_name = sdir.name
            sk_file_hashes: dict[str, str] = {}
            sk_rel_files: list[str] = []
            for f in sorted(sdir.rglob("*")):
                if f.is_symlink():
                    raise BundleVerificationError(f"Symlink forbidden inside skill {sk_name!r}: {f}")
                if not f.is_file():
                    continue
                if f.suffix.lower() in _FORBIDDEN_SKILL_EXTS and not allow_skill_scripts:
                    raise BundleVerificationError(
                        f"Supply-chain block: executable/script file forbidden when packing skill {sk_name!r}: {f.name}"
                    )
                inner_rel = f.relative_to(sdir).as_posix()
                bundle_rel = f"skills/{sk_dir_name}/{inner_rel}"
                _validate_rel_posix_path(bundle_rel)
                fbytes = f.read_bytes()
                if f.suffix.lower() in (".md", ".txt", ".yaml", ".yml", ".json"):
                    errs = _scan_text_safety(
                        bundle_rel,
                        fbytes.decode("utf-8", errors="replace"),
                        check_suspicious=True,
                        check_privacy=public,
                        denylist_terms=denylist_terms,
                    )
                    if errs:
                        raise BundleVerificationError("; ".join(errs))
                files_bytes[bundle_rel] = fbytes
                sk_file_hashes[inner_rel] = _bytes_sha256(fbytes)
                sk_rel_files.append(bundle_rel)
            md_sha = sk_file_hashes.get("SKILL.md")
            if not md_sha:
                raise BundleVerificationError(f"Skill {sk_name!r} missing SKILL.md")
            manifest_skills.append(
                {
                    "name": doc.name,
                    "dir": sk_dir_name,
                    "md_sha256": md_sha,
                    "package_sha256": canonical_sha256(sk_file_hashes),
                    "files": sorted(sk_rel_files),
                }
            )

    file_hashes = {rel: _bytes_sha256(data) for rel, data in sorted(files_bytes.items())}
    bundle_sha256 = canonical_sha256(file_hashes)

    manifest: dict[str, Any] = {
        "bundle_schema": BUNDLE_SCHEMA_VERSION,
        "visibility": "public" if public else "private",
        "person_id": rt.spec.person_id,
        "display_name": rt.spec.display_name,
        "persona": rt.spec.persona,
        "created_at": _now_iso(),
        "person_sha256": file_hashes["PERSON.yaml"],
        "bundle_sha256": bundle_sha256,
        "skills": manifest_skills,
        "cards": manifest_cards,
        "files": file_hashes,
        "redacted": {
            "stripped_knowledge_mounts": stripped_mounts,
            "stripped_project_origins": stripped_project_origins,
            "omitted_private_cards": omitted_private,
            "omitted_inactive_cards": omitted_inactive,
            "sanitized_calibration_history": sanitized_cal,
        },
        "identity": person_doc.get("identity"),
    }
    return files_bytes, manifest, missing_skills


def pack_person(
    rt: PersonRuntime,
    out_path: Path,
    *,
    fmt: str | None = None,
    public: bool = True,
    include_skills: bool = True,
    workspace_root: Path | None = None,
    extra_skill_dirs: list[Path] | None = None,
    allow_skill_scripts: bool = False,
    denylist: list[str] | tuple[str, ...] | None = None,
    denylist_path: Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Pack a Person into a self-contained directory or deterministic `.person.tar.gz` bundle."""
    target = Path(out_path).expanduser().resolve()
    resolved_fmt = fmt
    if resolved_fmt is None:
        if target.name.endswith((".tar.gz", ".tgz")):
            resolved_fmt = "tar.gz"
        else:
            resolved_fmt = "dir"
    if resolved_fmt not in ("dir", "tar.gz"):
        raise ValueError(f"Unsupported pack format {resolved_fmt!r} (expected 'dir' or 'tar.gz')")

    if target.exists() and not force:
        raise FileExistsError(f"Output path already exists: {target} (pass --force to overwrite)")

    files_bytes, manifest, missing_skills = build_person_bundle_files(
        rt,
        public=public,
        include_skills=include_skills,
        workspace_root=workspace_root,
        extra_skill_dirs=extra_skill_dirs,
        allow_skill_scripts=allow_skill_scripts,
        denylist=denylist,
        denylist_path=denylist_path,
    )
    manifest_bytes = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    if resolved_fmt == "dir":
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
        for rel, data in sorted(files_bytes.items()):
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        (target / "MANIFEST.json").write_bytes(manifest_bytes)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        all_entries = [("MANIFEST.json", manifest_bytes)] + sorted(files_bytes.items())
        with tarfile.open(target, "w:gz") as tf:
            for rel, data in all_entries:
                info = tarfile.TarInfo(name=rel)
                info.size = len(data)
                info.mtime = 0  # deterministic gzip/tar header
                info.mode = 0o644
                tf.addfile(info, io.BytesIO(data))

    return {
        "status": "packed",
        "person_id": rt.spec.person_id,
        "format": resolved_fmt,
        "visibility": manifest["visibility"],
        "out_path": str(target),
        "bundle_sha256": manifest["bundle_sha256"],
        "files_count": len(files_bytes),
        "cards_count": len(manifest["cards"]),
        "skills_bundled": [s["name"] for s in manifest["skills"]],
        "missing_skills": missing_skills,
        "redacted": manifest["redacted"],
    }


def _read_bundle_entries(bundle_path: Path) -> dict[str, bytes]:
    """Read all files from a bundle directory or `.person.tar.gz` safely (rejecting symlinks/traversal)."""
    src = Path(bundle_path).expanduser().resolve()
    if not src.exists():
        raise BundleVerificationError(f"Bundle path does not exist: {src}")

    entries: dict[str, bytes] = {}
    if src.is_dir():
        for f in sorted(src.rglob("*")):
            if f.is_symlink():
                raise BundleVerificationError(f"Symlink forbidden in bundle: {f}")
            if not f.is_file():
                continue
            rel = f.relative_to(src).as_posix()
            _validate_rel_posix_path(rel)
            entries[rel] = f.read_bytes()
        return entries

    if src.is_file():
        try:
            with tarfile.open(src, "r:*") as tf:
                total_bytes = 0
                for member in tf.getmembers():
                    if member.isdir():
                        continue
                    if member.issym() or member.islnk() or not member.isfile():
                        raise BundleVerificationError(f"Non-regular file or link forbidden in archive: {member.name!r}")
                    rel = member.name.lstrip("./") if member.name.startswith("./") else member.name
                    _validate_rel_posix_path(rel)
                    if member.size > MAX_REMOTE_BUNDLE_BYTES:
                        raise BundleVerificationError(f"Bundle member too large: {rel}")
                    fh = tf.extractfile(member)
                    if fh is None:
                        raise BundleVerificationError(f"Unreadable archive member: {rel}")
                    data = fh.read()
                    total_bytes += len(data)
                    if total_bytes > MAX_REMOTE_BUNDLE_BYTES:
                        raise BundleVerificationError("Bundle archive exceeds 10 MiB safety cap")
                    entries[rel] = data
        except tarfile.TarError as exc:
            raise BundleVerificationError(f"Invalid tar archive {src}: {exc}") from exc
        return entries

    raise BundleVerificationError(f"Unsupported bundle path: {src}")


def verify_person_bundle(
    bundle_path: Path,
    *,
    allow_skill_scripts: bool = False,
) -> dict[str, Any]:
    """Verify integrity, schema, paths, dual skill hashes, and supply-chain safety of a Person Bundle."""
    errors: list[str] = []
    warnings: list[str] = []
    try:
        entries = _read_bundle_entries(bundle_path)
    except BundleVerificationError as exc:
        return {
            "ok": False,
            "bundle_path": str(Path(bundle_path).expanduser().resolve()),
            "person_id": None,
            "bundle_sha256": None,
            "errors": [str(exc)],
            "warnings": [],
        }

    raw_manifest = entries.get("MANIFEST.json")
    if raw_manifest is None:
        errors.append("Missing MANIFEST.json in bundle")
        return {
            "ok": False,
            "bundle_path": str(Path(bundle_path).expanduser().resolve()),
            "person_id": None,
            "bundle_sha256": None,
            "errors": errors,
            "warnings": warnings,
        }

    try:
        manifest = json.loads(raw_manifest.decode("utf-8"))
    except Exception as exc:
        errors.append(f"Malformed MANIFEST.json: {exc}")
        return {
            "ok": False,
            "bundle_path": str(Path(bundle_path).expanduser().resolve()),
            "person_id": None,
            "bundle_sha256": None,
            "errors": errors,
            "warnings": warnings,
        }

    if not isinstance(manifest, dict) or manifest.get("bundle_schema") != BUNDLE_SCHEMA_VERSION:
        errors.append(
            f"Unsupported bundle_schema {manifest.get('bundle_schema')!r} (expected {BUNDLE_SCHEMA_VERSION!r})"
        )

    pid = str(manifest.get("person_id") or "").strip()
    if not _PERSON_ID_RE.fullmatch(pid):
        errors.append(f"Invalid person_id in MANIFEST.json: {pid!r}")

    declared_files = manifest.get("files")
    if not isinstance(declared_files, dict) or "PERSON.yaml" not in declared_files:
        errors.append("MANIFEST.json missing valid `files` table with PERSON.yaml")
        declared_files = {}

    actual_non_manifest = {k for k in entries.keys() if k != "MANIFEST.json"}
    declared_set = set(declared_files.keys())

    extra_files = sorted(actual_non_manifest - declared_set)
    if extra_files:
        errors.append(f"Undeclared extra files present in bundle: {', '.join(extra_files)}")

    missing_files = sorted(declared_set - actual_non_manifest)
    if missing_files:
        errors.append(f"Manifest-declared files missing from bundle: {', '.join(missing_files)}")

    recomputed_hashes: dict[str, str] = {}
    for rel, expected_sha in sorted(declared_files.items()):
        try:
            _validate_rel_posix_path(rel)
        except BundleVerificationError as exc:
            errors.append(str(exc))
            continue
        data = entries.get(rel)
        if data is None:
            continue
        got_sha = _bytes_sha256(data)
        recomputed_hashes[rel] = got_sha
        if got_sha != expected_sha:
            errors.append(f"SHA-256 mismatch for {rel}: expected {expected_sha[:12]}..., got {got_sha[:12]}...")

        suffix = Path(rel).suffix.lower()
        is_skill_file = rel.startswith("skills/")
        if is_skill_file and suffix in _FORBIDDEN_SKILL_EXTS and not allow_skill_scripts:
            errors.append(f"Supply-chain block: forbidden executable/script file in bundled skill: {rel}")
        if suffix in (".md", ".txt", ".yaml", ".yml", ".json"):
            txt = data.decode("utf-8", errors="replace")
            errors.extend(_scan_text_safety(rel, txt, check_suspicious=is_skill_file))

    recomputed_bundle_sha = canonical_sha256(recomputed_hashes) if recomputed_hashes else None
    if declared_files and manifest.get("bundle_sha256") != recomputed_bundle_sha:
        errors.append(
            f"bundle_sha256 mismatch: expected {manifest.get('bundle_sha256')}, got {recomputed_bundle_sha}"
        )

    if "PERSON.yaml" in recomputed_hashes and manifest.get("person_sha256") != recomputed_hashes["PERSON.yaml"]:
        errors.append("person_sha256 does not match PERSON.yaml digest")

    # Verify per-skill dual hashes (md_sha256 + package_sha256)
    for sk in manifest.get("skills") or []:
        if not isinstance(sk, dict):
            errors.append("Invalid skill entry in MANIFEST.json")
            continue
        sk_dir = str(sk.get("dir") or sk.get("name") or "").strip()
        prefix = f"skills/{sk_dir}/"
        inner_hashes = {
            rel[len(prefix) :]: sha
            for rel, sha in recomputed_hashes.items()
            if rel.startswith(prefix)
        }
        if not inner_hashes or "SKILL.md" not in inner_hashes:
            errors.append(f"Bundled skill {sk_dir!r} missing SKILL.md")
            continue
        if sk.get("md_sha256") != inner_hashes["SKILL.md"]:
            errors.append(f"Skill {sk_dir!r} md_sha256 mismatch")
        if sk.get("package_sha256") != canonical_sha256(inner_hashes):
            errors.append(f"Skill {sk_dir!r} package_sha256 mismatch")

    # Validate PERSON.yaml content matches manifest person_id
    if "PERSON.yaml" in entries:
        try:
            pdoc = yaml.safe_load(entries["PERSON.yaml"].decode("utf-8"))
            if not isinstance(pdoc, dict) or str(pdoc.get("person_id") or "") != pid:
                errors.append("PERSON.yaml person_id does not match MANIFEST.json person_id")
        except Exception as exc:
            errors.append(f"Invalid PERSON.yaml: {exc}")

    return {
        "ok": len(errors) == 0,
        "bundle_path": str(Path(bundle_path).expanduser().resolve()),
        "person_id": pid or None,
        "display_name": manifest.get("display_name"),
        "persona": manifest.get("persona"),
        "visibility": manifest.get("visibility"),
        "bundle_sha256": recomputed_bundle_sha,
        "files_count": len(declared_files),
        "skills": [s.get("name") for s in (manifest.get("skills") or []) if isinstance(s, dict)],
        "errors": errors,
        "warnings": warnings,
    }


def export_person(
    rt: PersonRuntime,
    *,
    target: str,
    public: bool = True,
    max_cards: int = 8,
    max_skill_chars: int = 2400,
    workspace_root: Path | None = None,
    extra_skill_dirs: list[Path] | None = None,
    endpoint_url: str = "",
    denylist: list[str] | tuple[str, ...] | None = None,
    denylist_path: Path | None = None,
) -> dict[str, Any]:
    """Compile a Person into a host-native standalone artifact (no `porg` required to consume).

    Targets:
      - `prompt`: plain Markdown system prompt
      - `skill`: single self-contained `SKILL.md` (Antigravity / Claude Code / Codex / Cursor)
      - `claude`: Claude Code subagent `.claude/agents/<person_id>.md`
      - `cursor`: Cursor rule `.cursor/rules/<person_id>.mdc`
      - `a2a`: standard A2A Agent Card (`agent.json`) with `x-persona-org` metadata
    """
    tgt = str(target or "").strip().lower()
    if tgt not in EXPORT_TARGETS:
        raise ValueError(f"Unsupported export target {target!r} (expected one of {', '.join(EXPORT_TARGETS)})")
    if tgt == "erc8434":
        from .erc import export_erc8434_aid

        return export_erc8434_aid(
            rt,
            public=public,
            workspace_root=workspace_root,
            extra_skill_dirs=extra_skill_dirs,
            endpoint_url=endpoint_url,
            denylist=denylist,
            denylist_path=denylist_path,
        )

    denylist_terms = (
        load_privacy_denylist(denylist=denylist, denylist_path=denylist_path) if public else []
    )
    cards, omitted_private, omitted_inactive = _select_bundle_cards(rt, public=public)
    top_cards = cards[: max(0, int(max_cards))]
    resolved_skills, missing_skills = _resolve_person_skills(
        rt, workspace_root=workspace_root, extra_skill_dirs=extra_skill_dirs
    )
    cal, _ = _sanitize_calibration(rt, public=public)
    steps = int(cal.get("total_steps") or 0)
    vfail = int(cal.get("validator_failures") or 0)
    vpass = round(((steps - vfail) / steps) * 100.0, 1) if steps > 0 else None
    is_blind = rt.spec.persona in _BLIND_PERSONAS

    # Compute deterministic content fingerprint for traceability
    files_bytes, manifest, _ = build_person_bundle_files(
        rt,
        public=public,
        include_skills=False,
        workspace_root=workspace_root,
        extra_skill_dirs=extra_skill_dirs,
        denylist=denylist,
        denylist_path=denylist_path,
    )
    bundle_sha = manifest["bundle_sha256"]

    def _render_core_markdown() -> str:
        lines: list[str] = [
            f"# {rt.spec.display_name} (`@{rt.spec.person_id}`)",
            "",
            f"- **Role / Persona**: `{rt.spec.persona}`" + (" *(strict blind critic — zero author chat)*" if is_blind else ""),
            f"- **Track Record**: {steps} steps"
            + (f" · {vpass}% validator pass" if vpass is not None else " · new")
            + f" · {len(top_cards)} active memory cards",
            f"- **Content Fingerprint**: `{bundle_sha[:16]}`",
            "",
        ]
        if rt.spec.traits:
            lines.append("## Operating Traits")
            for tr in rt.spec.traits:
                lines.append(f"- {tr}")
            lines.append("")

        if top_cards:
            lines.append("## Forged Field Lessons & Anti-Patterns")
            for c in top_cards:
                tag = "ANTI-PATTERN" if c.kind == "anti_pattern" else c.kind.upper()
                lines.append(f"### [{tag}] {c.title} (`{c.id}`)")
                lines.append(c.body.strip())
                lines.append("")

        if rt.spec.skills:
            lines.append("## Equipped Skills")
            for sk_name in rt.spec.skills:
                doc = resolved_skills.get(sk_name)
                if doc is None:
                    lines.append(f"- `{sk_name}` *(referenced skill not found locally)*")
                    continue
                lines.append(f"### Skill: `{doc.name}`")
                if doc.description:
                    lines.append(f"> {doc.description}")
                    lines.append("")
                snippet = doc.body.strip()
                if len(snippet) > max_skill_chars:
                    snippet = snippet[:max_skill_chars].rstrip() + "\n... [truncated for single-file export]"
                lines.append(snippet)
                lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    core_md = _render_core_markdown()
    short_desc = (
        f"{rt.spec.display_name} ({rt.spec.persona}): "
        + (rt.spec.traits[0][:140] if rt.spec.traits else f"Specialized {rt.spec.persona} persona")
    )

    if tgt == "prompt":
        content = core_md
        suggested_filename = f"{rt.spec.person_id}.prompt.md"
    elif tgt == "skill":
        fm = yaml.safe_dump(
            {
                "name": f"person-{rt.spec.person_id}",
                "description": short_desc,
            },
            sort_keys=False,
            allow_unicode=True,
        ).strip()
        content = f"---\n{fm}\n---\n\n{core_md}"
        suggested_filename = f"{rt.spec.person_id}-SKILL.md"
    elif tgt == "claude":
        tools_str = "Read, Grep, Glob" if is_blind else "Read, Edit, Write, Bash, Grep, Glob"
        fm = yaml.safe_dump(
            {
                "name": rt.spec.person_id,
                "description": short_desc,
                "tools": tools_str,
                "model": "inherit",
            },
            sort_keys=False,
            allow_unicode=True,
        ).strip()
        content = f"---\n{fm}\n---\n\n{core_md}"
        suggested_filename = f"{rt.spec.person_id}.md"
    elif tgt == "cursor":
        fm = yaml.safe_dump(
            {
                "description": short_desc,
                "alwaysApply": False,
            },
            sort_keys=False,
            allow_unicode=True,
        ).strip()
        content = f"---\n{fm}\n---\n\n{core_md}"
        suggested_filename = f"{rt.spec.person_id}.mdc"
    else:  # a2a
        a2a_skills = []
        for sk_name in rt.spec.skills:
            doc = resolved_skills.get(sk_name)
            a2a_skills.append(
                {
                    "id": sk_name,
                    "name": doc.name if doc else sk_name,
                    "description": doc.description if doc else "",
                    "tags": [rt.spec.persona, sk_name],
                }
            )
        card_payload: dict[str, Any] = {
            "protocolVersion": "0.2.0",
            "name": rt.spec.display_name,
            "description": short_desc,
            "url": endpoint_url or f"https://example.invalid/people/{rt.spec.person_id}",
            "version": "1.0.0",
            "capabilities": {
                "streaming": False,
                "pushNotifications": False,
                "stateTransitionHistory": True,
            },
            "defaultInputModes": ["text/plain", "application/json"],
            "defaultOutputModes": ["text/plain", "application/json"],
            "skills": a2a_skills,
            "x-persona-org": {
                "bundle_schema": BUNDLE_SCHEMA_VERSION,
                "person_id": rt.spec.person_id,
                "persona": rt.spec.persona,
                "is_blind": is_blind,
                "bundle_sha256": bundle_sha,
                "traits": list(rt.spec.traits),
                "active_cards_count": len(top_cards),
                "calibration": {
                    "total_steps": steps,
                    "validator_pass_rate": round((steps - vfail) / steps, 4) if steps else 1.0,
                    "human_approvals": int(cal.get("human_approvals") or 0),
                    "human_overrides": int(cal.get("human_overrides") or 0),
                },
                "identity": manifest.get("identity"),
            },
        }
        content = json.dumps(card_payload, indent=2, ensure_ascii=False) + "\n"
        suggested_filename = f"{rt.spec.person_id}.agent.json"

    if public:
        errs = _scan_text_safety(
            f"export:{tgt}",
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
        "target": tgt,
        "visibility": "public" if public else "private",
        "suggested_filename": suggested_filename,
        "bundle_sha256": bundle_sha,
        "cards_included": len(top_cards),
        "omitted_private_cards": omitted_private,
        "omitted_inactive_cards": omitted_inactive,
        "missing_skills": missing_skills,
        "bytes": len(content.encode("utf-8")),
        "content": content,
    }


def _install_bundle_entries(
    entries: dict[str, bytes],
    *,
    registry: PeopleRegistry,
    scope: str = "global",
    skills_dest_dir: Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Install already-verified bundle entries into target PeopleRegistry + skills directory."""
    pdoc = yaml.safe_load(entries["PERSON.yaml"].decode("utf-8"))
    pid = str(pdoc["person_id"]).strip()
    if not _PERSON_ID_RE.fullmatch(pid):
        raise BundleVerificationError(f"Invalid person_id {pid!r}")

    if scope == "local":
        if registry.local_dir is None:
            raise ValueError("Cannot pull into local scope without a workspace_root")
        dest_people_root = registry.local_dir
        dest_skills_root = skills_dest_dir or (registry.workspace_root / "skills")  # type: ignore[operator]
    else:
        dest_people_root = registry.global_dir
        dest_skills_root = skills_dest_dir or default_org_skills_dir()

    pdir = dest_people_root / pid
    if (pdir / "PERSON.yaml").exists() and not force:
        raise FileExistsError(
            f"Person {pid!r} already exists in {scope} scope ({pdir}); pass --force to overwrite"
        )
    if pdir.exists():
        shutil.rmtree(pdir)
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "cards").mkdir(exist_ok=True)

    installed_cards = 0
    skill_buckets: dict[str, dict[str, bytes]] = {}
    for rel, data in sorted(entries.items()):
        if rel == "MANIFEST.json":
            continue
        if rel in ("PERSON.yaml", "calibration.json"):
            (pdir / rel).write_bytes(data)
        elif rel.startswith("cards/"):
            out_c = pdir / rel
            out_c.parent.mkdir(parents=True, exist_ok=True)
            out_c.write_bytes(data)
            installed_cards += 1
        elif rel.startswith("skills/"):
            parts = rel.split("/", 2)
            if len(parts) == 3:
                sk_dir_name, inner_rel = parts[1], parts[2]
                skill_buckets.setdefault(sk_dir_name, {})[inner_rel] = data

    installed_skills: list[str] = []
    skipped_skills: list[str] = []
    dest_skills_root.mkdir(parents=True, exist_ok=True)
    for sk_dir_name, sk_files in sorted(skill_buckets.items()):
        sdest = dest_skills_root / sk_dir_name
        if sdest.exists() and not force:
            skipped_skills.append(sk_dir_name)
            continue
        if sdest.exists():
            shutil.rmtree(sdest)
        sdest.mkdir(parents=True, exist_ok=True)
        for inner_rel, data in sorted(sk_files.items()):
            fdest = sdest / inner_rel
            fdest.parent.mkdir(parents=True, exist_ok=True)
            fdest.write_bytes(data)
        installed_skills.append(sk_dir_name)

    rt = PersonRuntime(load_person(pdir, scope=scope))
    rt.reindex()
    return {
        "status": "pulled",
        "person_id": pid,
        "display_name": rt.spec.display_name,
        "persona": rt.spec.persona,
        "scope": scope,
        "root_dir": str(pdir),
        "cards_installed": installed_cards,
        "skills_installed": installed_skills,
        "skills_skipped_existing": skipped_skills,
    }


def _pack_from_pool_dir(
    pool_root: Path,
    person_id: str,
    *,
    allow_skill_scripts: bool = False,
) -> tuple[dict[str, bytes], dict[str, Any]]:
    """Build a verified in-memory bundle from a pool repository directory (`<pool>/people/<pid>`)."""
    pdir = (pool_root / "people" / person_id).resolve()
    if not (pdir / "PERSON.yaml").is_file():
        raise FileNotFoundError(f"Person {person_id!r} not found under {pool_root / 'people'}")
    rt = PersonRuntime(load_person(pdir, scope="global"))
    skills_dir = pool_root / "skills"
    extra = [skills_dir] if skills_dir.is_dir() else []
    files_bytes, manifest, _ = build_person_bundle_files(
        rt,
        public=True,
        include_skills=True,
        extra_skill_dirs=extra,
        allow_skill_scripts=allow_skill_scripts,
    )
    manifest_bytes = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    all_entries = {"MANIFEST.json": manifest_bytes, **files_bytes}
    return all_entries, manifest


def pull_person(
    source: str,
    *,
    registry: PeopleRegistry,
    scope: str = "global",
    skills_dest_dir: Path | None = None,
    force: bool = False,
    allow_skill_scripts: bool = False,
) -> dict[str, Any]:
    """Pull and install a Person (+ bundled skills) from a local bundle, pool dir, GitHub shorthand, or HTTPS URL.

    Supported `source` formats:
      - Local `.person.tar.gz` file or bundle directory (containing `MANIFEST.json`)
      - Local pool directory specifier: `<pool_dir>:<person_id>` or `<pool_dir>/people/<person_id>`
      - GitHub shorthand: `github:<owner>/<repo>/<person_id>[@ref]`
      - HTTPS URL pointing to a `.person.tar.gz` bundle
    """
    src_str = str(source or "").strip()
    if not src_str:
        raise ValueError("Empty pull source")

    # 1. GitHub shorthand: github:<owner>/<repo>/<person_id>[@ref]
    m_gh = _GITHUB_REF_RE.fullmatch(src_str)
    if m_gh:
        owner = m_gh.group("owner")
        repo = m_gh.group("repo")
        pid = m_gh.group("person_id")
        ref = m_gh.group("ref")
        repo_url = f"https://github.com/{owner}/{repo}.git"
        with tempfile.TemporaryDirectory(prefix="porg_pull_gh_") as tmp:
            clone_dir = Path(tmp) / "repo"
            cmd = ["git", "clone", "--depth", "1"]
            if ref:
                cmd.extend(["--branch", ref])
            cmd.extend([repo_url, str(clone_dir)])
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Failed to clone {repo_url} (exit {proc.returncode}): {(proc.stderr or proc.stdout).strip()}"
                )
            entries, manifest = _pack_from_pool_dir(
                clone_dir, pid, allow_skill_scripts=allow_skill_scripts
            )
            res = _install_bundle_entries(
                entries,
                registry=registry,
                scope=scope,
                skills_dest_dir=skills_dest_dir,
                force=force,
            )
            res["source"] = src_str
            res["bundle_sha256"] = manifest["bundle_sha256"]
            return res

    # 2. HTTPS bundle URL
    parsed = urllib.parse.urlparse(src_str)
    if parsed.scheme in ("https", "http"):
        if parsed.scheme != "https":
            raise BundleVerificationError(f"Only https:// URLs are allowed for remote bundles, got {src_str!r}")
        req = urllib.request.Request(src_str, headers={"User-Agent": "persona-org-pull/1"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read(MAX_REMOTE_BUNDLE_BYTES + 1)
        if len(raw) > MAX_REMOTE_BUNDLE_BYTES:
            raise BundleVerificationError("Remote bundle exceeds 10 MiB safety cap")
        with tempfile.TemporaryDirectory(prefix="porg_pull_url_") as tmp:
            arc = Path(tmp) / "bundle.person.tar.gz"
            arc.write_bytes(raw)
            v = verify_person_bundle(arc, allow_skill_scripts=allow_skill_scripts)
            if not v["ok"]:
                raise BundleVerificationError("Bundle verification failed: " + "; ".join(v["errors"]))
            entries = _read_bundle_entries(arc)
            res = _install_bundle_entries(
                entries,
                registry=registry,
                scope=scope,
                skills_dest_dir=skills_dest_dir,
                force=force,
            )
            res["source"] = src_str
            res["bundle_sha256"] = v["bundle_sha256"]
            return res

    # 3. Local pool specifier: <pool_dir>:<person_id>
    if ":" in src_str and not Path(src_str).exists():
        pool_part, pid_part = src_str.rsplit(":", 1)
        pool_dir = Path(pool_part).expanduser().resolve()
        if (pool_dir / "people" / pid_part / "PERSON.yaml").is_file():
            entries, manifest = _pack_from_pool_dir(
                pool_dir, pid_part, allow_skill_scripts=allow_skill_scripts
            )
            res = _install_bundle_entries(
                entries,
                registry=registry,
                scope=scope,
                skills_dest_dir=skills_dest_dir,
                force=force,
            )
            res["source"] = src_str
            res["bundle_sha256"] = manifest["bundle_sha256"]
            return res

    # 4. Local path: bundle dir / .person.tar.gz / direct <pool>/people/<pid> dir
    local_path = Path(src_str).expanduser().resolve()
    if not local_path.exists():
        raise FileNotFoundError(f"Pull source not found: {src_str!r}")

    if local_path.is_dir() and not (local_path / "MANIFEST.json").is_file() and (local_path / "PERSON.yaml").is_file():
        # Raw person directory (e.g. `<pool>/people/<pid>`)
        pool_root = local_path.parent.parent if local_path.parent.name == "people" else local_path.parent
        if (pool_root / "people" / local_path.name / "PERSON.yaml").is_file():
            entries, manifest = _pack_from_pool_dir(
                pool_root, local_path.name, allow_skill_scripts=allow_skill_scripts
            )
        else:
            rt = PersonRuntime(load_person(local_path, scope="global"))
            files_bytes, manifest, _ = build_person_bundle_files(
                rt, public=True, include_skills=True, allow_skill_scripts=allow_skill_scripts
            )
            manifest_bytes = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
            entries = {"MANIFEST.json": manifest_bytes, **files_bytes}
        res = _install_bundle_entries(
            entries,
            registry=registry,
            scope=scope,
            skills_dest_dir=skills_dest_dir,
            force=force,
        )
        res["source"] = str(local_path)
        res["bundle_sha256"] = manifest["bundle_sha256"]
        return res

    # Verified bundle dir or .person.tar.gz archive
    v = verify_person_bundle(local_path, allow_skill_scripts=allow_skill_scripts)
    if not v["ok"]:
        raise BundleVerificationError("Bundle verification failed: " + "; ".join(v["errors"]))
    entries = _read_bundle_entries(local_path)
    res = _install_bundle_entries(
        entries,
        registry=registry,
        scope=scope,
        skills_dest_dir=skills_dest_dir,
        force=force,
    )
    res["source"] = str(local_path)
    res["bundle_sha256"] = v["bundle_sha256"]
    return res


STARTERS_DIR = Path(__file__).resolve().parent / "starters"


def list_starter_people() -> list[str]:
    """Return sorted person_ids bundled in the built-in public starter pack."""
    p_root = STARTERS_DIR / "people"
    if not p_root.is_dir():
        return []
    return sorted(
        d.name for d in p_root.iterdir() if d.is_dir() and (d / "PERSON.yaml").is_file()
    )


def install_starter_pack(
    *,
    registry: PeopleRegistry | None = None,
    scope: str = "global",
    skills_dest_dir: Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Install the built-in sanitized Starter Pack (People + Skills) without overwriting existing People unless `force=True`."""
    reg = registry or PeopleRegistry()
    installed_people: list[str] = []
    skipped_people: list[str] = []
    installed_skills: list[str] = []
    skipped_skills: list[str] = []
    seen_inst_sk: set[str] = set()
    seen_skip_sk: set[str] = set()

    existing_ids = {str(p["person_id"]) for p in reg.list_all(include_inactive=True)}
    for pid in list_starter_people():
        if pid in existing_ids and not force:
            skipped_people.append(pid)
            continue
        entries, _ = _pack_from_pool_dir(STARTERS_DIR, pid, allow_skill_scripts=False)
        res = _install_bundle_entries(
            entries,
            registry=reg,
            scope=scope,
            skills_dest_dir=skills_dest_dir,
            force=force,
        )
        installed_people.append(pid)
        for sk in res.get("skills_installed") or []:
            if sk not in seen_inst_sk:
                seen_inst_sk.add(sk)
                installed_skills.append(sk)
        for sk in res.get("skills_skipped_existing") or []:
            if sk not in seen_skip_sk and sk not in seen_inst_sk:
                seen_skip_sk.add(sk)
                skipped_skills.append(sk)

    return {
        "status": "installed" if installed_people else "up_to_date",
        "scope": scope,
        "people_installed": installed_people,
        "people_skipped": skipped_people,
        "skills_installed": installed_skills,
        "skills_skipped": skipped_skills,
    }

