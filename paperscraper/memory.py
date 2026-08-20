"""Memory: persistent, deduped storage of verified papers.

Three layers (all under the configured memory dir):
  1. papers.db    -- SQLite: one row per unique paper, plus theme tags/provenance.
  2. events.jsonl -- append-only audit log of every action (provenance trail).
  3. bibliography.md (rendered on demand) -- human-readable annotated bibliography.

Dedup key priority: DOI -> normalized-title. Re-storing the same paper updates
it (merges theme tags, keeps best metadata) rather than duplicating.

This gives the pipeline PERSISTENT MEMORY: on the next run, prior verified
findings are never lost or contradicted, and re-runs never create duplicates.
"""
from __future__ import annotations
import json
import re
import sqlite3
import time
from pathlib import Path

from .common import load_config

_norm_re = re.compile(r"[^a-z0-9 ]+")


def _norm_title(t: str) -> str:
    return _norm_re.sub("", (t or "").lower()).strip()


def _conn() -> sqlite3.Connection:
    cfg = load_config()
    dbp = Path(cfg["memory"]["db"])
    dbp.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(dbp))
    c.row_factory = sqlite3.Row
    return c


def init_db() -> None:
    with _conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS papers (
                key TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                year INTEGER,
                venue TEXT,
                venue_type TEXT,
                doi TEXT,
                ids TEXT,
                sources TEXT,
                n_sources INTEGER,
                cited_by INTEGER,
                oa_url TEXT,
                landing_url TEXT,
                quartile TEXT,
                quartile_source TEXT,
                scimago_url TEXT,
                doi_resolves INTEGER,
                status TEXT,
                confirmation TEXT DEFAULT 'none',
                themes TEXT,
                notes TEXT,
                first_seen TEXT,
                last_updated TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_quartile ON papers(quartile);
            CREATE INDEX IF NOT EXISTS idx_status ON papers(status);
            """
        )
        cols = {r[1] for r in c.execute("PRAGMA table_info(papers)").fetchall()}
        if "confirmation" not in cols:
            c.execute("ALTER TABLE papers ADD COLUMN confirmation TEXT DEFAULT 'none'")


def _key(rec: dict) -> str:
    if rec.get("doi"):
        return rec["doi"]
    return "title::" + _norm_title(rec.get("title", ""))


def log_event(kind: str, payload: dict) -> None:
    cfg = load_config()
    p = Path(cfg["memory"]["events_jsonl"])
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                            "kind": kind, **payload}, ensure_ascii=False) + "\n")


def upsert_paper(rec: dict, theme: str | None = None, note: str | None = None) -> str:
    """Insert or merge a paper record. Returns the dedup key."""
    init_db()
    key = _key(rec)
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with _conn() as c:
        row = c.execute("SELECT * FROM papers WHERE key=?", (key,)).fetchone()
        themes = set()
        notes = ""
        first_seen = now
        if row:
            themes = set(json.loads(row["themes"] or "[]"))
            notes = row["notes"] or ""
            first_seen = row["first_seen"] or now
        if theme:
            themes.add(theme)
        if note and note not in notes:
            notes = (notes + " | " + note).strip(" |")
        c.execute(
            """
            INSERT INTO papers
              (key,title,year,venue,venue_type,doi,ids,sources,n_sources,cited_by,
               oa_url,landing_url,quartile,quartile_source,scimago_url,doi_resolves,
               status,confirmation,themes,notes,first_seen,last_updated)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(key) DO UPDATE SET
              title=excluded.title, year=excluded.year, venue=excluded.venue,
              venue_type=excluded.venue_type, doi=excluded.doi, ids=excluded.ids,
              sources=excluded.sources, n_sources=excluded.n_sources,
              cited_by=MAX(papers.cited_by, excluded.cited_by),
              oa_url=COALESCE(excluded.oa_url, papers.oa_url),
              landing_url=COALESCE(excluded.landing_url, papers.landing_url),
              quartile=excluded.quartile, quartile_source=excluded.quartile_source,
              scimago_url=excluded.scimago_url, doi_resolves=excluded.doi_resolves,
              status=excluded.status, confirmation=excluded.confirmation,
              themes=excluded.themes, notes=excluded.notes,
              last_updated=excluded.last_updated
            """,
            (key, rec.get("title"), rec.get("year"), rec.get("venue"),
             rec.get("venue_type"), rec.get("doi"), json.dumps(rec.get("ids") or {}),
             json.dumps(rec.get("sources") or []), rec.get("n_sources"),
             rec.get("cited_by"), rec.get("oa_url"), rec.get("landing_url"),
             rec.get("quartile"), rec.get("quartile_source"), rec.get("scimago_url"),
             int(bool(rec.get("doi_resolves"))), rec.get("status"),
             rec.get("confirmation") or "none",
             json.dumps(sorted(themes)), notes, first_seen, now),
        )
    log_event("upsert", {"key": key, "theme": theme, "status": rec.get("status"),
                         "quartile": rec.get("quartile")})
    return key


def all_papers(where: str = "", args: tuple = ()) -> list[dict]:
    init_db()
    with _conn() as c:
        sql = "SELECT * FROM papers"
        if where:
            sql += " WHERE " + where
        sql += " ORDER BY (status!='confirmed'), cited_by DESC"
        rows = c.execute(sql, args).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["ids"] = json.loads(d["ids"] or "{}")
        d["sources"] = json.loads(d["sources"] or "[]")
        d["themes"] = json.loads(d["themes"] or "[]")
        out.append(d)
    return out


def stats() -> dict:
    ps = all_papers()
    return {
        "total": len(ps),
        "confirmed": sum(1 for p in ps if p["status"] == "confirmed"),
        "q1": sum(1 for p in ps if p["quartile"] == "Q1"),
        "conference": sum(1 for p in ps if p["quartile"] == "NA-conference"),
        "unknown_quartile": sum(1 for p in ps if p["quartile"] == "unknown"),
    }


def _access_link(p: dict) -> str:
    if p.get("oa_url"):
        return p["oa_url"]
    if p.get("doi"):
        return f"https://doi.org/{p['doi']}"
    if p.get("landing_url"):
        return p["landing_url"]
    return ""


def render_bibliography() -> str:
    cfg = load_config()
    project = cfg.get("project", {}).get("name", "PaperScraper")
    theme_labels = {k: v.get("label", k) for k, v in cfg.get("themes", {}).items()}
    accept = set(cfg.get("quartile", {}).get("accept_quartiles", ["Q1"]))
    where = "status='confirmed'"
    if accept:
        placeholders = ",".join("?" for _ in accept)
        where += f" AND quartile IN ({placeholders})"
        ps = all_papers(where, tuple(accept))
    else:
        ps = all_papers(where)
    accept_label = "/".join(sorted(accept)) or "all"
    lines = [f"# {project} — {accept_label} Annotated Bibliography (auto-generated)",
             "", f"_Generated from papers.db; {len(ps)} confirmed records._", ""]
    by_theme: dict[str, list[dict]] = {}
    for p in ps:
        for t in (p["themes"] or ["(untagged)"]):
            by_theme.setdefault(t, []).append(p)
    for theme in list(theme_labels) + [t for t in by_theme if t not in theme_labels]:
        items = by_theme.get(theme)
        if not items:
            continue
        lines.append(f"## {theme_labels.get(theme, theme)}")
        for p in sorted(items, key=lambda x: -(x["cited_by"] or 0)):
            gs = "https://scholar.google.com/scholar?q=" + \
                 re.sub(r"\s+", "+", (p["title"] or "")[:120])
            lines.append(f"- **{p['title']}** ({p['year']}). *{p['venue']}* "
                         f"[{p['quartile']}]. Cited {p['cited_by']}.")
            lines.append(f"  - Access: {_access_link(p)}")
            lines.append(f"  - Google Scholar: {gs}")
            if p.get("scimago_url"):
                lines.append(f"  - Scimago: {p['scimago_url']}")
        lines.append("")
    return "\n".join(lines)


def write_bibliography() -> Path:
    cfg = load_config()
    p = Path(cfg["memory"]["bibliography_md"])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render_bibliography(), encoding="utf-8")
    log_event("render_bibliography", {"path": str(p)})
    return p
