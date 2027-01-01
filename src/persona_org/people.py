"""First-class `Person` instance layer (`person = new Persona(...)`) with dual-scope storage (project-local + global ~/.persona-org/people/), SQLite FTS5 utility memory, and cross-project calibration."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import datetime as dt
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from typing import Any, Iterator

import yaml

from .spec import canonical_sha256, check_answer_guard, file_sha256


class StaleVersionError(RuntimeError):
    """Raised on optimistic CAS `base_version` mismatch."""

VALID_PERSON_STATUSES = frozenset({"active", "benched", "retired"})
VALID_CARD_KINDS = frozenset({"lesson", "skill", "anti_pattern", "transfer"})
VALID_CARD_STATUSES = frozenset({"active", "merged", "evicted"})

_PERSON_ID_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
_CARD_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def default_global_people_dir() -> Path:
    """Global talent pool root (`~/.persona-org/people`, overridable via PERSONA_ORG_HOME)."""
    base = os.environ.get("PERSONA_ORG_HOME")
    if base:
        return Path(base).expanduser().resolve() / "people"
    return (Path.home() / ".persona-org" / "people").expanduser().resolve()


def _today() -> str:
    return dt.date.today().isoformat()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class PersonCard:
    id: str
    title: str
    kind: str
    status: str
    general: bool
    created: str
    last_used: str
    uses: int
    helpful: int
    unhelpful: int
    tags: list[str]
    sources: list[str]
    project_origin: str
    invalidated_if: str
    merged_from: list[str]
    merged_into: str
    body: str


@dataclass(frozen=True)
class PersonSpec:
    person_id: str
    display_name: str
    persona: str
    status: str
    model_binding: dict[str, Any]
    traits: tuple[str, ...]
    knowledge_mounts: tuple[dict[str, Any], ...]
    scope: str  # "local" | "global"
    root_dir: Path
    source_path: Path
    sha256: str
    skills: tuple[str, ...] = ()
    created_at: str = ""
    updated_at: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


def _serialize_card(card: PersonCard) -> str:
    fm = {
        "id": card.id,
        "title": card.title,
        "kind": card.kind,
        "status": card.status,
        "general": bool(card.general),
        "created": card.created,
        "last_used": card.last_used,
        "uses": int(card.uses),
        "helpful": int(card.helpful),
        "unhelpful": int(card.unhelpful),
        "tags": list(card.tags),
        "sources": list(card.sources),
        "project_origin": card.project_origin,
        "invalidated_if": card.invalidated_if,
        "merged_from": list(card.merged_from),
        "merged_into": card.merged_into,
    }
    return (
        "---\n"
        + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
        + "\n---\n\n"
        + card.body.strip()
        + "\n"
    )


def _as_str_list(val: Any) -> list[str]:
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, str):
        return [x.strip() for x in val.split(",") if x.strip()]
    return []


def _parse_card(path: Path) -> PersonCard:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or indirect card file: {path}")
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if not m:
        raise ValueError(f"{path.name}: missing or malformed YAML frontmatter")
    meta = yaml.safe_load(m.group(1))
    if not isinstance(meta, dict):
        raise ValueError(f"{path.name}: frontmatter must be a YAML mapping")
    body = m.group(2).strip()
    raw_gen = meta.get("general", False)
    is_gen = raw_gen if isinstance(raw_gen, bool) else str(raw_gen).strip().lower() in ("true", "yes", "1")
    created = str(meta.get("created") or _today())
    return PersonCard(
        id=str(meta["id"]).strip(),
        title=str(meta["title"]).strip(),
        kind=str(meta.get("kind") or "lesson").strip(),
        status=str(meta.get("status") or "active").strip(),
        general=is_gen,
        created=created,
        last_used=str(meta.get("last_used") or created),
        uses=int(meta.get("uses") or 0),
        helpful=int(meta.get("helpful") or 0),
        unhelpful=int(meta.get("unhelpful") or 0),
        tags=_as_str_list(meta.get("tags")),
        sources=_as_str_list(meta.get("sources")),
        project_origin=str(meta.get("project_origin") or "").strip(),
        invalidated_if=str(meta.get("invalidated_if") or "").strip(),
        merged_from=_as_str_list(meta.get("merged_from")),
        merged_into=str(meta.get("merged_into") or "").strip(),
        body=body,
    )


def _fts_query(raw: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+", raw or "")
    if not tokens:
        return '""'
    return " OR ".join(f'"{t}"' for t in tokens[:24])


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def search_markdown_kb(
    mount_path: Path,
    query: str,
    *,
    tags: list[str] | None = None,
    max_cards: int = 4,
    anonymize: bool = False,
    disallow_under: tuple[Path, ...] = (),
) -> list[dict[str, Any]]:
    """Zero-dependency reader for external Markdown frontmatter card directories (symlinks rejected)."""
    raw_root = Path(mount_path).expanduser()
    if raw_root.is_symlink() or not raw_root.is_dir():
        return []
    root = raw_root.resolve()
    disallow_res = tuple(Path(p).resolve() for p in disallow_under)
    req_tags = {t.strip().casefold() for t in (tags or ()) if t.strip()}
    q_tokens = {t.lower() for t in re.findall(r"[A-Za-z0-9_.-]{2,}|[\u4e00-\u9fff]{2,}", query or "")}
    hits: list[dict[str, Any]] = []
    for md in sorted(root.glob("*.md")):
        if md.is_symlink() or not md.is_file():
            continue
        md_res = md.resolve()
        if root not in md_res.parents:
            continue
        if any(md_res == d or d in md_res.parents for d in disallow_res):
            continue
        try:
            text = md.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        meta: dict[str, Any] = {}
        body = text.strip()
        m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
        if m:
            body = m.group(2).strip()
            try:
                loaded = yaml.safe_load(m.group(1))
                if isinstance(loaded, dict):
                    meta = loaded
            except Exception:
                meta = {}
        if str(meta.get("status") or "active") != "active":
            continue
        title = str(meta.get("title") or md.stem)
        if anonymize and check_answer_guard(f"{title}\n{body}"):
            continue
        card_tags = {t.casefold() for t in _as_str_list(meta.get("tags"))}
        if req_tags and not (req_tags & card_tags):
            continue
        blob = f"{meta.get('id', md.stem)} {title} {' '.join(card_tags)} {body}".lower()
        tok_hits = sum(1 for t in q_tokens if t in blob) if q_tokens else 1
        if q_tokens and tok_hits == 0 and not req_tags:
            continue
        helpful = _safe_int(meta.get("helpful"), 0)
        unhelpful = _safe_int(meta.get("unhelpful"), 0)
        score = tok_hits * 2.0 + (helpful - unhelpful) * 0.5 + (1.5 if req_tags else 0.0)
        hits.append(
            {
                "id": str(meta.get("id") or md.stem),
                "title": title,
                "tags": sorted(card_tags),
                "helpful": helpful,
                "unhelpful": unhelpful,
                "score": round(score, 3),
                "source_mount": str(root),
                "body": body[:600],
            }
        )
    hits.sort(key=lambda x: (-x["score"], x["id"]))
    return hits[:max_cards]


@contextmanager
def _file_lock(lock_path: Path) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as lfh:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lfh.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                msvcrt.locking(lfh.fileno(), msvcrt.LK_UNLCK, 1)
            return
        import fcntl

        fcntl.flock(lfh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lfh.fileno(), fcntl.LOCK_UN)


def _atomic_write_text(
    target: Path,
    content: str,
    *,
    expected_sha256: str | None = None,
) -> str:
    """Lock-guarded, optimistic-CAS atomic text write via temp file + os.replace."""
    lock_path = target.parent / f".{target.name}.lock"
    with _file_lock(lock_path):
        if expected_sha256 is not None:
            current_sha = file_sha256(target) if target.is_file() else ""
            if current_sha != expected_sha256:
                raise StaleVersionError(
                    f"Optimistic CAS conflict on {target.name}: expected base_version={expected_sha256[:12]!r}, "
                    f"actual={current_sha[:12]!r}"
                )
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, target)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        return hashlib.sha256(content.encode("utf-8")).hexdigest()


def load_person(person_dir: Path, *, scope: str) -> PersonSpec:
    pfile = person_dir / "PERSON.yaml"
    if pfile.is_symlink() or not pfile.is_file():
        raise ValueError(f"Missing or indirect PERSON.yaml in {person_dir}")
    data = yaml.safe_load(pfile.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError(f"Invalid PERSON.yaml schema in {pfile}")
    pid = str(data.get("person_id") or "").strip()
    if not _PERSON_ID_RE.fullmatch(pid):
        raise ValueError(f"Invalid person_id in {pfile}: {pid!r}")
    persona = str(data.get("persona") or "").strip()
    if not persona:
        raise ValueError(f"PERSON.yaml missing persona class name in {pfile}")
    status = str(data.get("status") or "active").strip()
    if status not in VALID_PERSON_STATUSES:
        raise ValueError(f"Invalid person status {status!r} in {pfile}")
    mb = data.get("model_binding") or {}
    if not isinstance(mb, dict):
        raise ValueError(f"model_binding must be a mapping in {pfile}")
    traits = tuple(str(x).strip() for x in (data.get("traits") or []) if str(x).strip())
    skills = tuple(str(x).strip() for x in (data.get("skills") or []) if str(x).strip())
    mounts_raw = data.get("knowledge_mounts") or []
    mounts: list[dict[str, Any]] = []
    for m in mounts_raw:
        if not isinstance(m, dict) or not str(m.get("path") or "").strip():
            raise ValueError(f"Invalid knowledge_mounts entry in {pfile}: {m!r}")
        if m.get("read_only", True) is not True:
            raise ValueError(f"knowledge_mounts must set read_only: true in {pfile}")
        mounts.append(
            {
                "path": str(m["path"]).strip(),
                "tags": [str(t).strip() for t in (m.get("tags") or []) if str(t).strip()],
                "read_only": True,
                "max_cards": int(m.get("max_cards") or 4),
            }
        )
    return PersonSpec(
        person_id=pid,
        display_name=str(data.get("display_name") or pid).strip(),
        persona=persona,
        status=status,
        model_binding={
            "provider": str(mb.get("provider") or "").strip() or None,
            "model": str(mb.get("model") or "").strip() or None,
        },
        traits=traits,
        knowledge_mounts=tuple(mounts),
        scope=scope,
        root_dir=person_dir.resolve(),
        source_path=pfile.resolve(),
        sha256=file_sha256(pfile),
        skills=skills,
        created_at=str(data.get("created_at") or ""),
        updated_at=str(data.get("updated_at") or ""),
        metadata=dict(data.get("metadata") or {}),
    )


class PersonRuntime:
    """Manages an instantiated Person's FTS5 utility memory cards and cross-project calibration dossier."""

    def __init__(self, spec: PersonSpec) -> None:
        self.spec = spec
        self.cards_dir = spec.root_dir / "cards"
        self.db_path = spec.root_dir / ".memory_fts.sqlite3"
        self.calibration_path = spec.root_dir / "calibration.json"

    def reload(self) -> PersonSpec:
        self.spec = load_person(self.spec.root_dir, scope=self.spec.scope)
        return self.spec

    def update_spec_atomic(
        self,
        updates: dict[str, Any],
        *,
        expected_sha256: str | None = None,
    ) -> PersonSpec:
        """Apply updates to PERSON.yaml with optimistic concurrency control (`base_version`) and atomic replace."""
        pfile = self.spec.source_path
        expected = self.spec.sha256 if expected_sha256 is None else expected_sha256
        lock_path = pfile.parent / f".{pfile.name}.lock"
        with _file_lock(lock_path):
            actual_sha = file_sha256(pfile) if pfile.is_file() else ""
            if expected and actual_sha != expected:
                raise StaleVersionError(
                    f"Optimistic CAS conflict on {pfile}: expected base_version={expected[:12]!r}, "
                    f"actual={actual_sha[:12]!r}"
                )
            doc = yaml.safe_load(pfile.read_text(encoding="utf-8")) or {}
            doc.update(updates)
            doc["updated_at"] = _now_iso()
            serialized = yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".PERSON.", suffix=".tmp", dir=str(pfile.parent))
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(serialized)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp_path, pfile)
            except BaseException:
                tmp_path.unlink(missing_ok=True)
                raise
        return self.reload()

    def equip_skill(self, skill_name: str) -> dict[str, Any]:
        sn = skill_name.strip()
        if not sn:
            raise ValueError("Skill name cannot be empty")
        raw = yaml.safe_load(self.spec.source_path.read_text(encoding="utf-8"))
        cur = [str(x).strip() for x in (raw.get("skills") or []) if str(x).strip()]
        if sn not in cur:
            cur.append(sn)
        raw["skills"] = cur
        raw["updated_at"] = _now_iso()
        self.spec.source_path.write_text(
            yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )
        self.reload()
        return {"person_id": self.spec.person_id, "equipped": sn, "skills": list(self.spec.skills)}

    def unequip_skill(self, skill_name: str) -> dict[str, Any]:
        sn = skill_name.strip()
        raw = yaml.safe_load(self.spec.source_path.read_text(encoding="utf-8"))
        cur = [str(x).strip() for x in (raw.get("skills") or []) if str(x).strip() and str(x).strip() != sn]
        raw["skills"] = cur
        raw["updated_at"] = _now_iso()
        self.spec.source_path.write_text(
            yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )
        self.reload()
        return {"person_id": self.spec.person_id, "unequipped": sn, "skills": list(self.spec.skills)}

    def graduate_to_skill(
        self,
        skill_name: str,
        *,
        card_ids: list[str] | None = None,
        min_helpful: int = 1,
        description: str | None = None,
        dest_root: Path | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Distill high-utility personal cards into a reusable organization SKILL.md."""
        from .skills_engine import graduate_cards_to_skill

        active = self.list_cards(include_inactive=False)
        if card_ids:
            by_id = {c.id: c for c in active}
            missing = [cid for cid in card_ids if cid not in by_id]
            if missing:
                raise ValueError(f"Unknown or inactive card IDs for {self.spec.person_id!r}: {missing}")
            selected = [by_id[cid] for cid in card_ids]
        else:
            selected = [
                c for c in active if c.general and c.helpful >= min_helpful and c.unhelpful == 0
            ]
            if not selected:
                raise ValueError(
                    f"No active general cards for {self.spec.person_id!r} meet general=True, "
                    f"min_helpful>={min_helpful}, and unhelpful==0."
                )
        return graduate_cards_to_skill(
            person_id=self.spec.person_id,
            persona_name=self.spec.persona,
            cards=selected,
            skill_name=skill_name,
            description=description,
            dest_root=dest_root,
            force=force,
        )

    def list_cards(self, *, include_inactive: bool = False) -> list[PersonCard]:
        if not self.cards_dir.is_dir():
            return []
        cards = [_parse_card(p) for p in sorted(self.cards_dir.glob("*.md"))]
        if not include_inactive:
            cards = [c for c in cards if c.status == "active"]
        return cards

    def reindex(self) -> int:
        cards = self.list_cards(include_inactive=True)
        if self.db_path.exists():
            self.db_path.unlink()
        self.spec.root_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                """
                CREATE TABLE cards (
                    id TEXT PRIMARY KEY,
                    title TEXT,
                    kind TEXT,
                    status TEXT,
                    general INTEGER,
                    created TEXT,
                    last_used TEXT,
                    uses INTEGER,
                    helpful INTEGER,
                    unhelpful INTEGER,
                    tags TEXT,
                    sources TEXT,
                    project_origin TEXT,
                    invalidated_if TEXT,
                    body TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE cards_fts USING fts5(
                    id UNINDEXED,
                    title,
                    tags,
                    body
                )
                """
            )
            for c in cards:
                tags_s = " ".join(c.tags)
                sources_s = ", ".join(c.sources)
                conn.execute(
                    "INSERT INTO cards VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        c.id, c.title, c.kind, c.status, int(c.general), c.created, c.last_used,
                        c.uses, c.helpful, c.unhelpful, tags_s, sources_s,
                        c.project_origin, c.invalidated_if, c.body,
                    ),
                )
                conn.execute(
                    "INSERT INTO cards_fts VALUES (?,?,?,?)",
                    (c.id, c.title, tags_s, c.body),
                )
            conn.commit()
        finally:
            conn.close()
        return len(cards)

    def add_card(
        self,
        *,
        card_id: str,
        title: str,
        body: str,
        kind: str = "lesson",
        general: bool = False,
        tags: list[str] | None = None,
        sources: list[str] | None = None,
        project_origin: str = "",
        invalidated_if: str = "Superseded by stronger controlled evidence.",
        today: str | None = None,
    ) -> PersonCard:
        if not _CARD_ID_RE.fullmatch(card_id):
            raise ValueError(f"Invalid card_id: {card_id!r}")
        if kind not in VALID_CARD_KINDS:
            raise ValueError(f"Invalid card kind: {kind!r}")
        if general:
            ag = check_answer_guard(f"{title}\n{body}")
            if ag:
                raise ValueError(f"General person memory card failed Answer-Guard: {ag}")
        now = today or _today()
        card = PersonCard(
            id=card_id,
            title=title.strip(),
            kind=kind,
            status="active",
            general=bool(general),
            created=now,
            last_used=now,
            uses=0,
            helpful=0,
            unhelpful=0,
            tags=[t.strip() for t in (tags or ()) if t.strip()],
            sources=[s.strip() for s in (sources or ()) if s.strip()],
            project_origin=project_origin.strip(),
            invalidated_if=invalidated_if.strip(),
            merged_from=[],
            merged_into="",
            body=body.strip(),
        )
        self.cards_dir.mkdir(parents=True, exist_ok=True)
        (self.cards_dir / f"{card.id}.md").write_text(_serialize_card(card), encoding="utf-8")
        self.reindex()
        return card

    def _fts_is_stale(self) -> bool:
        if not self.db_path.is_file():
            return True
        if not self.cards_dir.is_dir():
            return False
        db_mtime = self.db_path.stat().st_mtime
        md_files = list(self.cards_dir.glob("*.md"))
        if any(f.stat().st_mtime > db_mtime for f in md_files):
            return True
        try:
            conn = sqlite3.connect(self.db_path)
            try:
                cnt = conn.execute("SELECT COUNT(*) FROM cards").fetchone()[0]
            finally:
                conn.close()
            return int(cnt) != len(md_files)
        except sqlite3.Error:
            return True

    @staticmethod
    def _origin_matches(project_origin: str, excluded_project: str | None) -> bool:
        if not excluded_project or not project_origin:
            return False
        origins = {x.strip() for x in project_origin.split(",") if x.strip()}
        return excluded_project.strip() in origins

    def search_cards(
        self,
        query: str,
        *,
        top_k: int = 5,
        general_only: bool = False,
        exclude_project: str | None = None,
    ) -> list[dict[str, Any]]:
        all_active = self.list_cards(include_inactive=False)
        if not all_active:
            return []
        if self._fts_is_stale():
            self.reindex()

        rows: list[sqlite3.Row] = []
        if query and query.strip():
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            try:
                sql = """
                    SELECT c.id, bm25(cards_fts) AS bm25_score
                    FROM cards_fts
                    JOIN cards c ON c.id = cards_fts.id
                    WHERE cards_fts MATCH ? AND c.status = 'active'
                """
                params: list[Any] = [_fts_query(query)]
                if general_only:
                    sql += " AND c.general = 1"
                rows = conn.execute(sql, params).fetchall()
            except sqlite3.Error:
                rows = []
            finally:
                conn.close()

        # FTS ranks candidates. Check eligibility against the current Markdown cards
        # even when no rows matched and legacy utility fallback is used.
        ranks = {r["id"]: -float(r["bm25_score"]) for r in rows}
        matches, fallback = [], []
        for c in all_active:
            if self._origin_matches(c.project_origin, exclude_project):
                continue
            if general_only and (not c.general or check_answer_guard(f"{c.title}\n{c.body}")):
                continue
            topics = [t[6:].strip() for t in c.tags if t.startswith("topic:")]
            if topics and not any(
                topic and re.search(rf"(?<![a-z0-9_]){re.escape(topic)}(?![a-z0-9_])", query, re.I)
                for topic in topics
            ):
                continue
            # A literal topic can match beyond FTS's token cap or inside Chinese text.
            target = matches if topics or c.id in ranks else fallback
            target.append(
                {
                    "id": c.id,
                    "title": c.title,
                    "kind": c.kind,
                    "general": c.general,
                    "uses": c.uses,
                    "helpful": c.helpful,
                    "unhelpful": c.unhelpful,
                    "invalidated_if": c.invalidated_if,
                    "project_origin": c.project_origin,
                    "score": round(ranks.get(c.id, 0.0) + (c.helpful - c.unhelpful) * 0.5, 3),
                    "body": c.body,
                }
            )

        scored = matches or fallback
        scored.sort(key=lambda x: (-x["score"], x["id"]))
        return scored[:top_k]

    def record_card_use(self, card_id: str, *, helpful: bool, today: str | None = None) -> PersonCard:
        cid = str(card_id or "").strip()
        if not _CARD_ID_RE.fullmatch(cid):
            raise ValueError(f"Invalid card_id: {card_id!r}")
        p = (self.cards_dir / f"{cid}.md").resolve()
        if self.cards_dir.resolve() not in p.parents or p.is_symlink() or not p.is_file():
            raise FileNotFoundError(f"Card not found for person {self.spec.person_id!r}: {cid!r}")
        card = _parse_card(p)
        card.uses += 1
        if helpful:
            card.helpful += 1
        else:
            card.unhelpful += 1
        card.last_used = today or _today()
        p.write_text(_serialize_card(card), encoding="utf-8")
        self.reindex()
        return card

    def merge_cards(
        self,
        source_ids: list[str],
        *,
        new_id: str,
        title: str,
        body: str,
        kind: str = "lesson",
        general: bool = False,
        today: str | None = None,
    ) -> PersonCard:
        if len(source_ids) < 2:
            raise ValueError("merge_cards requires at least 2 source card IDs")
        if not _CARD_ID_RE.fullmatch(new_id):
            raise ValueError(f"Invalid merged card new_id: {new_id!r}")
        if kind not in VALID_CARD_KINDS:
            raise ValueError(f"Invalid card kind: {kind!r}")
        for sid in source_ids:
            if not _CARD_ID_RE.fullmatch(sid):
                raise ValueError(f"Invalid source card_id: {sid!r}")
        src_cards = [_parse_card(self.cards_dir / f"{sid}.md") for sid in source_ids]
        now = today or _today()
        if general:
            ag = check_answer_guard(f"{title}\n{body}")
            if ag:
                raise ValueError(f"Merged general card failed Answer-Guard: {ag}")
        origins = sorted(
            {
                orig.strip()
                for c in src_cards
                for orig in (c.project_origin or "").split(",")
                if orig.strip()
            }
        )
        merged = PersonCard(
            id=new_id,
            title=title.strip(),
            kind=kind,
            status="active",
            general=bool(general),
            created=now,
            last_used=now,
            uses=sum(c.uses for c in src_cards),
            helpful=sum(c.helpful for c in src_cards),
            unhelpful=sum(c.unhelpful for c in src_cards),
            tags=sorted({t for c in src_cards for t in c.tags}),
            sources=sorted({s for c in src_cards for s in c.sources}),
            project_origin=", ".join(origins),
            invalidated_if="Superseded by stronger controlled evidence.",
            merged_from=list(source_ids),
            merged_into="",
            body=body.strip(),
        )
        (self.cards_dir / f"{merged.id}.md").write_text(_serialize_card(merged), encoding="utf-8")
        for c in src_cards:
            c.status = "merged"
            c.merged_into = new_id
            (self.cards_dir / f"{c.id}.md").write_text(_serialize_card(c), encoding="utf-8")
        self.reindex()
        return merged

    def evict_cards(
        self,
        *,
        stale_days: int = 30,
        apply: bool = False,
        today: str | None = None,
    ) -> list[dict[str, str]]:
        ref = dt.date.fromisoformat(today or _today())
        candidates: list[dict[str, str]] = []
        for c in self.list_cards(include_inactive=False):
            age_days = (ref - dt.date.fromisoformat(c.last_used)).days
            reason = ""
            if c.uses >= 2 and c.unhelpful > c.helpful:
                reason = f"negative utility ({c.helpful}+/{c.unhelpful}-)"
            elif age_days >= stale_days and c.helpful == 0:
                reason = f"stale {age_days}d with 0 helpful uses"
            if reason:
                candidates.append({"id": c.id, "kind": c.kind, "reason": reason})
                if apply:
                    arch_dir = self.spec.root_dir / ".archive" / "cards"
                    arch_dir.mkdir(parents=True, exist_ok=True)
                    src_card = self.cards_dir / f"{c.id}.md"
                    if src_card.is_file():
                        (arch_dir / f"{c.id}.md").write_text(src_card.read_text(encoding="utf-8"), encoding="utf-8")
                    c.status = "evicted"
                    _atomic_write_text(src_card, _serialize_card(c))
        if apply and candidates:
            self.reindex()
        return candidates

    def evict_card(self, card_id: str, *, reason: str = "") -> PersonCard:
        """Mark a single active card as `evicted` and reindex FTS5 (used by Prune-before-Promote)."""
        for c in self.list_cards(include_inactive=False):
            if c.id == card_id:
                c.status = "evicted"
                if reason and not c.invalidated_if:
                    c.invalidated_if = reason.strip()
                (self.cards_dir / f"{c.id}.md").write_text(_serialize_card(c), encoding="utf-8")
                self.reindex()
                return c
        raise ValueError(f"Active card {card_id!r} not found on person {self.spec.person_id!r}")

    # --- Cross-project Calibration Dossier ---

    def load_calibration(self) -> dict[str, Any]:
        if not self.calibration_path.is_file():
            return {
                "schema_version": 1,
                "person_id": self.spec.person_id,
                "persona": self.spec.persona,
                "total_steps": 0,
                "projects_worked": [],
                "total_cost_usd": 0.0,
                "total_tokens": 0,
                "verdict_counts": {},
                "validator_failures": 0,
                "prose_only_rebuttals": 0,
                "human_approvals": 0,
                "human_overrides": 0,
                "recent_history": [],
            }
        return json.loads(self.calibration_path.read_text(encoding="utf-8"))

    def _save_calibration(self, cal: dict[str, Any]) -> None:
        self.spec.root_dir.mkdir(parents=True, exist_ok=True)
        cal["updated_at"] = _now_iso()
        _atomic_write_text(
            self.calibration_path,
            json.dumps(cal, indent=2, ensure_ascii=False) + "\n",
        )

    def record_step_outcome(
        self,
        *,
        project_id: str,
        verdict: str,
        cost_usd: float = 0.0,
        tokens: int = 0,
        decision_id: str = "",
        validator_ok: bool = True,
        prose_only_rebuttal: bool = False,
    ) -> dict[str, Any]:
        lock_path = self.calibration_path.parent / ".calibration.json.lock"
        with _file_lock(lock_path):
            cal = self.load_calibration()
            cal["total_steps"] = int(cal.get("total_steps") or 0) + 1
            projs = list(cal.get("projects_worked") or [])
            if project_id and project_id not in projs:
                projs.append(project_id)
            cal["projects_worked"] = projs
            cal["total_cost_usd"] = round(float(cal.get("total_cost_usd") or 0.0) + float(cost_usd or 0.0), 6)
            cal["total_tokens"] = int(cal.get("total_tokens") or 0) + int(tokens or 0)
            vc = dict(cal.get("verdict_counts") or {})
            if verdict:
                vc[verdict] = int(vc.get(verdict) or 0) + 1
            cal["verdict_counts"] = vc
            if not validator_ok:
                cal["validator_failures"] = int(cal.get("validator_failures") or 0) + 1
            if prose_only_rebuttal:
                cal["prose_only_rebuttals"] = int(cal.get("prose_only_rebuttals") or 0) + 1
            hist = list(cal.get("recent_history") or [])
            hist.append(
                {
                    "at": _now_iso(),
                    "project_id": project_id,
                    "decision_id": decision_id,
                    "verdict": verdict,
                    "cost_usd": round(float(cost_usd or 0.0), 6),
                    "tokens": int(tokens or 0),
                    "validator_ok": bool(validator_ok),
                }
            )
            cal["recent_history"] = hist[-30:]
            cal["updated_at"] = _now_iso()
            serialized = json.dumps(cal, indent=2, ensure_ascii=False) + "\n"
            fd, tmp_name = tempfile.mkstemp(prefix=".cal.", suffix=".tmp", dir=str(self.calibration_path.parent))
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(serialized)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp_path, self.calibration_path)
            except BaseException:
                tmp_path.unlink(missing_ok=True)
                raise
            return cal

    def record_human_outcome(self, *, action: str, decision_id: str = "") -> dict[str, Any]:
        cal = self.load_calibration()
        if action == "approve":
            cal["human_approvals"] = int(cal.get("human_approvals") or 0) + 1
        elif action == "override":
            cal["human_overrides"] = int(cal.get("human_overrides") or 0) + 1
        self._save_calibration(cal)
        return cal

    def calibration_summary(self) -> dict[str, Any]:
        cal = self.load_calibration()
        steps = int(cal.get("total_steps") or 0)
        approvals = int(cal.get("human_approvals") or 0)
        overrides = int(cal.get("human_overrides") or 0)
        resolved = approvals + overrides
        vfail = int(cal.get("validator_failures") or 0)
        return {
            "total_steps": steps,
            "projects_count": len(cal.get("projects_worked") or []),
            "projects_worked": list(cal.get("projects_worked") or []),
            "total_cost_usd": float(cal.get("total_cost_usd") or 0.0),
            "avg_cost_usd": round(float(cal.get("total_cost_usd") or 0.0) / steps, 6) if steps else 0.0,
            "total_tokens": int(cal.get("total_tokens") or 0),
            "validator_pass_rate": round((steps - vfail) / steps, 4) if steps else 1.0,
            "human_approvals": approvals,
            "human_overrides": overrides,
            "human_approval_rate": round(approvals / resolved, 4) if resolved else None,
            "active_cards": len(self.list_cards(include_inactive=False)),
        }


class PeopleRegistry:
    """Dual-scope talent pool: project-local `<workspace>/people/` overrides global `~/.persona-org/people/`."""

    def __init__(
        self,
        workspace_root: Path | None = None,
        *,
        global_dir: Path | None = None,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve() if workspace_root else None
        self.local_dir = (self.workspace_root / "people") if self.workspace_root else None
        self.global_dir = (global_dir or default_global_people_dir()).expanduser().resolve()

    def create(
        self,
        person_id: str,
        *,
        persona: str,
        display_name: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        traits: list[str] | None = None,
        skills: list[str] | None = None,
        knowledge_mounts: list[dict[str, Any]] | None = None,
        scope: str = "global",
        force: bool = False,
    ) -> PersonRuntime:
        if not _PERSON_ID_RE.fullmatch(person_id):
            raise ValueError(f"Invalid person_id {person_id!r} (expected lowercase slug)")
        if scope not in ("global", "local"):
            raise ValueError(f"Scope must be 'global' or 'local', got {scope!r}")
        if scope == "local":
            if self.local_dir is None:
                raise ValueError("Cannot create local person without a workspace_root")
            base = self.local_dir
        else:
            base = self.global_dir

        pdir = base / person_id
        pfile = pdir / "PERSON.yaml"
        if pfile.exists() and not force:
            raise FileExistsError(f"Person {person_id!r} already exists in {scope} scope ({pdir}); pass --force to overwrite")

        now = _now_iso()
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "cards").mkdir(exist_ok=True)
        doc = {
            "schema_version": 1,
            "person_id": person_id,
            "display_name": (display_name or person_id).strip(),
            "persona": persona.strip(),
            "status": "active",
            "model_binding": {
                "provider": provider.strip() if provider else None,
                "model": model.strip() if model else None,
            },
            "traits": [t.strip() for t in (traits or ()) if t.strip()],
            "skills": [s.strip() for s in (skills or ()) if s.strip()],
            "knowledge_mounts": list(knowledge_mounts or ()),
            "created_at": now,
            "updated_at": now,
        }
        pfile.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
        spec = load_person(pdir, scope=scope)
        rt = PersonRuntime(spec)
        rt.reindex()
        return rt

    def get(self, person_id: str) -> PersonRuntime | None:
        if not _PERSON_ID_RE.fullmatch(str(person_id or "").strip()):
            raise ValueError(f"Invalid person_id {person_id!r} (expected lowercase slug)")
        pid = person_id.strip()
        if self.local_dir and (self.local_dir / pid / "PERSON.yaml").is_file():
            return PersonRuntime(load_person(self.local_dir / pid, scope="local"))
        if (self.global_dir / pid / "PERSON.yaml").is_file():
            return PersonRuntime(load_person(self.global_dir / pid, scope="global"))
        return None

    def require(self, person_id: str) -> PersonRuntime:
        rt = self.get(person_id)
        if rt is None:
            raise ValueError(
                f"Person {person_id!r} not found in local ({self.local_dir}) or global ({self.global_dir}) pool. "
                f"Create one with: porg people create {person_id} --persona <role>"
            )
        return rt

    def list_all(
        self,
        *,
        persona: str | None = None,
        include_inactive: bool = False,
        errors_out: list[dict[str, str]] | None = None,
    ) -> list[dict[str, Any]]:
        found: dict[str, PersonRuntime] = {}
        # Global first, then local overrides global!
        if self.global_dir.is_dir():
            for pfile in sorted(self.global_dir.glob("*/PERSON.yaml")):
                try:
                    rt = PersonRuntime(load_person(pfile.parent, scope="global"))
                    found[rt.spec.person_id] = rt
                except Exception as exc:
                    if errors_out is not None:
                        errors_out.append({"scope": "global", "path": str(pfile), "error": str(exc)})
        if self.local_dir and self.local_dir.is_dir():
            for pfile in sorted(self.local_dir.glob("*/PERSON.yaml")):
                try:
                    rt = PersonRuntime(load_person(pfile.parent, scope="local"))
                    found[rt.spec.person_id] = rt
                except Exception as exc:
                    if errors_out is not None:
                        errors_out.append({"scope": "local", "path": str(pfile), "error": str(exc)})

        out: list[dict[str, Any]] = []
        for pid in sorted(found.keys()):
            rt = found[pid]
            if persona and rt.spec.persona != persona:
                continue
            if not include_inactive and rt.spec.status != "active":
                continue
            out.append(
                {
                    "person_id": rt.spec.person_id,
                    "display_name": rt.spec.display_name,
                    "persona": rt.spec.persona,
                    "status": rt.spec.status,
                    "scope": rt.spec.scope,
                    "model_binding": rt.spec.model_binding,
                    "traits": list(rt.spec.traits),
                    "skills": list(rt.spec.skills),
                    "knowledge_mounts": list(rt.spec.knowledge_mounts),
                    "calibration": rt.calibration_summary(),
                    "root_dir": str(rt.spec.root_dir),
                }
            )
        return out

    def rank_candidates(
        self,
        role: str,
        *,
        task_text: str = "",
        domain: str = "",
        preferred_skills: tuple[str, ...] | list[str] = (),
        people_cache: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Rank active candidates matching `role` by Bayesian-smoothed calibration + task relevance."""
        pool = people_cache if people_cache is not None else self.list_all(include_inactive=False)
        cands = [p for p in pool if p.get("persona") == role and p.get("status", "active") == "active"]
        if not cands:
            return []

        ranked: list[tuple[tuple[float, float, int, int, str], dict[str, Any]]] = []
        for cand in cands:
            cards: list[PersonCard] | None = None
            root_dir_raw = cand.get("root_dir")
            if task_text and root_dir_raw:
                try:
                    pdir = Path(str(root_dir_raw))
                    if (pdir / "PERSON.yaml").is_file():
                        rt = PersonRuntime(load_person(pdir, scope=str(cand.get("scope") or "global")))
                        cards = rt.list_cards(include_inactive=False)
                except Exception:
                    cards = None
            sc = score_person_candidate(
                cand,
                task_text=task_text,
                domain=domain,
                preferred_skills=preferred_skills,
                cards=cards,
            )
            cal = cand.get("calibration") or {}
            enriched = {**cand, "recruitment_score": sc}
            sort_key = (
                sc["total_score"],
                sc["relevance_score"],
                int(cal.get("total_steps") or 0),
                int(cal.get("active_cards") or 0),
                str(cand.get("person_id") or ""),
            )
            ranked.append((sort_key, enriched))

        ranked.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in ranked]

    def select_best(
        self,
        role: str,
        *,
        task_text: str = "",
        domain: str = "",
        preferred_skills: tuple[str, ...] | list[str] = (),
        people_cache: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        """Select the top-ranked active Person for `role` given optional task context."""
        ranked = self.rank_candidates(
            role,
            task_text=task_text,
            domain=domain,
            preferred_skills=preferred_skills,
            people_cache=people_cache,
        )
        return ranked[0] if ranked else None


_RECRUIT_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "from", "that", "this", "into", "onto", "over", "under",
        "build", "fix", "add", "run", "use", "new", "app", "code", "project", "task", "bug",
        "feature", "our", "your", "all", "any", "via", "using", "based", "make", "get", "set",
        "test", "tests", "work", "write", "create", "update", "improve", "clean", "best",
        "review", "audit", "check", "strict", "blind", "agent", "person", "persona", "team",
    }
)
_RECRUIT_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_-]*|[\u4e00-\u9fff]{2,}")


def _tokenize_recruitment_text(text: str) -> set[str]:
    tokens: set[str] = set()
    for raw in _RECRUIT_TOKEN_RE.findall((text or "").lower()):
        if raw.isascii():
            parts = [p for p in re.split(r"[_-]+", raw) if len(p) >= 2 and p not in _RECRUIT_STOPWORDS]
            if len(raw) >= 2 and raw not in _RECRUIT_STOPWORDS:
                tokens.add(raw)
            tokens.update(parts)
        else:
            tokens.add(raw)
            if len(raw) > 2:
                for i in range(len(raw) - 1):
                    tokens.add(raw[i : i + 2])
    return tokens


def score_person_candidate(
    person: dict[str, Any],
    *,
    task_text: str = "",
    domain: str = "",
    preferred_skills: tuple[str, ...] | list[str] = (),
    cards: list[PersonCard] | None = None,
) -> dict[str, Any]:
    """Compute Bayesian-smoothed calibration + task-relevance recruitment score for one Person.

    Design invariants:
      1. Conservative Empirical-Bayes smoothing (`Beta(3.5, 1.5)` prior mean 0.70 on validator pass
         rate; `Beta(3.4, 0.6)` prior mean 0.85 on human approval rate) prevents 0-step newcomers
         from beating seasoned veterans while still demoting persistently failing candidates.
      2. Bounded lexical & skill task-relevance (`0.0..0.75`) matches squad/domain specialists
         (e.g., PALE vs generic Systems, LaTeX paper vs RL AutoResearch) without requiring SQLite writes.
    """
    cal = person.get("calibration") or {}
    steps = max(0, int(cal.get("total_steps") or 0))
    raw_vpass = cal.get("validator_pass_rate")
    vpass_val = float(raw_vpass) if raw_vpass is not None else 1.0
    vpass_val = max(0.0, min(1.0, vpass_val))
    passed = max(0, min(steps, round(vpass_val * steps)))
    smooth_vpass = (passed + 3.5) / (steps + 5.0)

    approvals = max(0, int(cal.get("human_approvals") or 0))
    overrides = max(0, int(cal.get("human_overrides") or 0))
    resolved = approvals + overrides
    if resolved == 0 and cal.get("human_approval_rate") is not None:
        # Handle synthetic dicts in tests that only provide human_approval_rate without raw counts
        hr = max(0.0, min(1.0, float(cal["human_approval_rate"])))
        smooth_happ = (hr * 2.0 + 3.4) / 6.0
    else:
        smooth_happ = (approvals + 3.4) / (resolved + 4.0)

    active_cards = max(0, int(cal.get("active_cards") or (len(cards) if cards else 0)))
    exp_bonus = min(0.06, 0.018 * math.log1p(steps))
    card_bonus = min(0.03, 0.004 * active_cards)
    calibration_score = round(smooth_vpass * smooth_happ + exp_bonus + card_bonus, 4)

    # Task-relevance scoring (pure read-only lexical + skill + memory-card overlap)
    # Prioritize explicit task_text tokens; only fall back to generic domain tokens when task_text is empty.
    query_tokens = _tokenize_recruitment_text(task_text)
    if not query_tokens and domain:
        query_tokens = _tokenize_recruitment_text(domain)
    pref_sk_set = {str(s).strip().lower() for s in (preferred_skills or ()) if str(s).strip()}

    raw_rel = 0.0
    matched_terms: set[str] = set()
    matched_skills: list[str] = []
    matched_cards = 0

    person_skills = [str(s).strip().lower() for s in (person.get("skills") or []) if str(s).strip()]
    if pref_sk_set and person_skills:
        overlap_pref = [s for s in person_skills if s in pref_sk_set]
        if overlap_pref:
            raw_rel += min(1.2, 0.4 * len(overlap_pref))
            matched_skills.extend(overlap_pref)

    if query_tokens:
        id_blob = " ".join(
            [
                str(person.get("person_id") or ""),
                str(person.get("display_name") or ""),
                " ".join(str(x) for x in (cal.get("projects_worked") or [])),
            ]
        )
        id_hits = query_tokens & _tokenize_recruitment_text(id_blob)
        if id_hits:
            raw_rel += min(10.0, 2.5 * len(id_hits))
            matched_terms.update(id_hits)

        sk_tokens = _tokenize_recruitment_text(" ".join(person_skills))
        sk_hits = query_tokens & sk_tokens
        if sk_hits:
            raw_rel += min(8.0, 2.0 * len(sk_hits))
            matched_terms.update(sk_hits)
            for s in person_skills:
                if (query_tokens & _tokenize_recruitment_text(s)) and s not in matched_skills:
                    matched_skills.append(s)

        trait_tokens = _tokenize_recruitment_text(" ".join(str(t) for t in (person.get("traits") or [])))
        tr_hits = query_tokens & trait_tokens
        if tr_hits:
            raw_rel += min(5.0, 1.0 * len(tr_hits))
            matched_terms.update(tr_hits)

        if cards:
            card_hit_scores: list[float] = []
            for card in cards:
                if card.status != "active":
                    continue
                ctags = _tokenize_recruitment_text(" ".join(card.tags))
                cblob = _tokenize_recruitment_text(f"{card.title} {card.project_origin} {card.body[:400]}")
                tag_hits = query_tokens & ctags
                body_hits = query_tokens & cblob
                if tag_hits or body_hits:
                    matched_cards += 1
                    matched_terms.update(tag_hits)
                    matched_terms.update(body_hits)
                    cscore = min(2.0, 0.8 * len(tag_hits) + 0.45 * len(body_hits))
                    card_hit_scores.append(cscore)
            if card_hit_scores:
                card_hit_scores.sort(reverse=True)
                raw_rel += min(4.5, sum(card_hit_scores[:3]))

    relevance_score = round(0.75 * (1.0 - math.exp(-raw_rel / 4.5)), 4) if raw_rel > 0.0 else 0.0
    total_score = round(calibration_score + relevance_score, 4)

    return {
        "total_score": total_score,
        "calibration_score": calibration_score,
        "relevance_score": relevance_score,
        "smooth_validator_pass_rate": round(smooth_vpass, 4),
        "smooth_human_approval_rate": round(smooth_happ, 4),
        "matched_terms": sorted(matched_terms)[:10],
        "matched_skills": matched_skills,
        "matched_cards": matched_cards,
    }

