"""Verify: the anti-hallucination gate.

Takes raw candidates (from search, possibly across several queries/sources) and
produces CONFIRMED paper records:

  - Cluster candidates that refer to the same paper (same DOI, else fuzzy
    title + close year).
  - A cluster is `confirmed` only if it appears in >= min_sources_confirmed
    distinct sources OR (optionally) has a DOI that resolves via Crossref.
  - Attach the quartile ruling (table lookup) to each record.
  - Every record is validated against a Pydantic schema; malformed -> dropped.

A record with no resolvable ID (DOI/openalex/arxiv/s2) is marked
status="unverified" and MUST NOT be presented as an established fact.
"""
from __future__ import annotations
import re
from typing import Literal

from pydantic import BaseModel, field_validator
from rapidfuzz import fuzz

from .common import load_config, get_json
from . import search
from . import quartile


class PaperRecord(BaseModel):
    title: str
    year: int | None = None
    venue: str | None = None
    venue_type: str | None = None
    doi: str | None = None
    ids: dict = {}
    sources: list[str] = []
    n_sources: int = 0
    cited_by: int | None = None
    oa_url: str | None = None
    landing_url: str | None = None
    quartile: str = "unknown"
    quartile_source: str = "unknown"
    scimago_url: str | None = None
    doi_resolves: bool = False
    confirmation: str = "none"  # multi_source | doi_resolved | none
    status: Literal["confirmed", "unverified"] = "unverified"

    @field_validator("title")
    @classmethod
    def _title_nonempty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("empty title")
        return v.strip()


_norm_re = re.compile(r"[^a-z0-9 ]+")


def _norm_title(t: str) -> str:
    return _norm_re.sub("", (t or "").lower()).strip()


def _same_paper(a: dict, b: dict, thr: int) -> bool:
    if a.get("doi") and b.get("doi") and a["doi"] == b["doi"]:
        return True
    ta, tb = _norm_title(a.get("title", "")), _norm_title(b.get("title", ""))
    if not ta or not tb:
        return False
    if fuzz.token_set_ratio(ta, tb) < thr:
        return False
    ya, yb = a.get("year"), b.get("year")
    if ya and yb and abs(int(ya) - int(yb)) > 1:
        return False
    return True


def _doi_resolves(doi: str) -> bool:
    if not doi:
        return False
    d = get_json(f"https://api.crossref.org/works/{doi}")
    return bool(d and d.get("status") == "ok")


def cluster(cands: list[dict], thr: int) -> list[list[dict]]:
    clusters: list[list[dict]] = []
    for c in cands:
        placed = False
        for cl in clusters:
            if _same_paper(c, cl[0], thr):
                cl.append(c)
                placed = True
                break
        if not placed:
            clusters.append([c])
    return clusters


def merge_cluster(cl: list[dict]) -> dict:
    canonical = sorted(
        cl, key=lambda r: (bool(r.get("doi")), len(r.get("title") or "")), reverse=True
    )[0]
    sources = sorted({c["source"] for c in cl})
    ids = {}
    for c in cl:
        if c.get("doi"):
            ids["doi"] = c["doi"]
        sid = c.get("source_id")
        if sid and str(sid).startswith("https://openalex.org/"):
            ids["openalex"] = sid
        if sid and str(sid).lower().startswith("arxiv"):
            ids["arxiv"] = sid
    cites = max([c.get("cited_by") or 0 for c in cl] or [0])
    oa = next((c.get("oa_url") for c in cl if c.get("oa_url")), None)
    landing = next((c.get("landing_url") for c in cl if c.get("landing_url")), None)
    return {
        "title": canonical.get("title"),
        "year": canonical.get("year"),
        "venue": canonical.get("venue"),
        "venue_type": canonical.get("venue_type"),
        "doi": canonical.get("doi"),
        "ids": ids,
        "sources": sources,
        "n_sources": len(sources),
        "cited_by": cites,
        "oa_url": oa,
        "landing_url": landing,
    }


def verify_candidates(cands: list[dict], *, resolve_doi: bool = True) -> list[PaperRecord]:
    cfg = load_config()
    thr = cfg["verification"]["title_match_threshold"]
    min_src = cfg["verification"]["min_sources_confirmed"]

    records: list[PaperRecord] = []
    for cl in cluster(cands, thr):
        merged = merge_cluster(cl)
        ql = quartile.lookup(merged["venue"], merged.get("venue_type"))
        merged["quartile"] = ql["quartile"]
        merged["quartile_source"] = ql["source"]
        merged["scimago_url"] = ql["scimago_url"]

        has_id = bool(merged["ids"])
        multi_source = merged["n_sources"] >= min_src

        doi_ok = False
        if resolve_doi and not multi_source and merged.get("doi"):
            if "crossref" in merged.get("sources", []):
                doi_ok = True
            else:
                doi_ok = _doi_resolves(merged["doi"])
        merged["doi_resolves"] = doi_ok or (multi_source and bool(merged.get("doi")))

        single_doi_ok = cfg["verification"].get("single_source_doi_confirms", False)
        if multi_source:
            merged["confirmation"] = "multi_source"
            confirmed = True
        elif doi_ok and single_doi_ok:
            merged["confirmation"] = "doi_resolved"
            confirmed = True
        else:
            merged["confirmation"] = "none"
            confirmed = False

        if cfg["verification"]["require_resolvable_id"] and not has_id:
            confirmed = False
            merged["confirmation"] = "none"
        merged["status"] = "confirmed" if confirmed else "unverified"

        try:
            records.append(PaperRecord(**merged))
        except Exception:
            continue  # schema-invalid -> dropped (anti-hallucination)
    records.sort(key=lambda r: (r.status != "confirmed", -(r.cited_by or 0)))
    return records


def search_and_verify(query: str, per: int = 15) -> list[PaperRecord]:
    return verify_candidates(search.search_all(query, per))
