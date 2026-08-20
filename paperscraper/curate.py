"""Auto-curate: config-driven, hands-off relevance filtering.

This replaces the manual shortlist-approval gate. A verified paper is KEPT for
publishing only if it passes all configured rules:

  1. status == "confirmed"                          (anti-hallucination)
  2. quartile in curation.accept_quartiles          (quality bar; e.g. [Q1])
  3. year >= curation.min_year (if set)             (recency, optional)
  4. cited_by >= curation.min_citations (if set)    (impact, optional)
  5. relevance: title/venue contains >= curation.min_relevance_hits terms from
     curation.relevance_keywords (case-insensitive substring) -- unless the list
     is empty, in which case relevance is not enforced.
  6. off-topic drop: title/venue contains NONE of curation.offtopic_keywords.

Every accepted/rejected decision returns a reason string so the run is
auditable. Nothing here calls the network -- it operates on stored records.
"""
from __future__ import annotations
from dataclasses import dataclass

from .common import load_config


@dataclass
class Decision:
    keep: bool
    reason: str


def _haystack(p: dict) -> str:
    return f"{p.get('title') or ''} {p.get('venue') or ''}".lower()


def _count_hits(text: str, terms: list[str]) -> int:
    return sum(1 for t in terms if t.lower() in text)


def judge(p: dict) -> Decision:
    """Decide whether a single stored paper record should be published."""
    cfg = load_config()
    cur = cfg.get("curation", {})

    if p.get("status") != "confirmed":
        return Decision(False, f"not confirmed (status={p.get('status')})")

    accept_q = set(cur.get("accept_quartiles")
                   or cfg.get("quartile", {}).get("accept_quartiles", ["Q1"]))
    if accept_q and p.get("quartile") not in accept_q:
        return Decision(False, f"quartile {p.get('quartile')} not in {sorted(accept_q)}")

    min_year = cur.get("min_year")
    if min_year and (p.get("year") or 0) < min_year:
        return Decision(False, f"year {p.get('year')} < min_year {min_year}")

    min_cites = cur.get("min_citations")
    if min_cites and (p.get("cited_by") or 0) < min_cites:
        return Decision(False, f"cited_by {p.get('cited_by')} < min_citations {min_cites}")

    text = _haystack(p)

    offtopic = cur.get("offtopic_keywords") or []
    hit = next((t for t in offtopic if t.lower() in text), None)
    if hit:
        return Decision(False, f"off-topic keyword matched: '{hit}'")

    relevance = cur.get("relevance_keywords") or []
    if relevance:
        need = int(cur.get("min_relevance_hits", 1))
        hits = _count_hits(text, relevance)
        if hits < need:
            return Decision(False, f"relevance hits {hits} < required {need}")
        return Decision(True, f"relevant ({hits} hit(s), {p.get('quartile')})")

    return Decision(True, f"kept ({p.get('quartile')})")


def curate(papers: list[dict]) -> tuple[list[dict], list[tuple[dict, str]]]:
    """Split papers into (kept, rejected_with_reason).

    Kept records are ordered by curation.sort: 'citations' (default) or 'year'.
    """
    cfg = load_config()
    cur = cfg.get("curation", {})
    kept: list[dict] = []
    rejected: list[tuple[dict, str]] = []
    for p in papers:
        d = judge(p)
        if d.keep:
            kept.append(p)
        else:
            rejected.append((p, d.reason))

    sort_key = cur.get("sort", "citations")
    if sort_key == "year":
        kept.sort(key=lambda x: (-(x.get("year") or 0), -(x.get("cited_by") or 0)))
    else:
        kept.sort(key=lambda x: -(x.get("cited_by") or 0))

    limit = cur.get("max_papers")
    if limit:
        kept = kept[:limit]
    return kept, rejected
