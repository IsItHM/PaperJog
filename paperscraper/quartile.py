"""Quartile: assign a journal quartile (Q1/Q2/...) to a venue name.

The quartile is a LOOKUP, never a model opinion. Priority:
  1. curated Scimago table (data/scimago_sjr.csv) via fuzzy venue match
  2. OpenAlex source h-index fallback (secondary signal) -> "hindex_proxy"
  3. otherwise "unknown"

Every ruling carries a `source` field so provenance is explicit:
    curated_table | hindex_proxy | unknown | conference

Conferences (CVPR/NeurIPS/ICLR ...) are NOT in Scimago and are flagged
venue_type=conference (surfaced separately, never silently as "Q1").
"""
from __future__ import annotations
import csv
from functools import lru_cache
from pathlib import Path

from rapidfuzz import fuzz, process

from .common import load_config, get_json

CONF_MARKERS = (
    "conference", "proceedings", "cvpr", "iccv", "eccv", "neurips",
    "nips", "iclr", "icml", "aaai", "ijcai", "workshop", "symposium",
    "igarss", "acm sigspatial", "cvprw", "wacv",
)


@lru_cache(maxsize=1)
def _load_table() -> list[dict]:
    cfg = load_config()
    path = Path(cfg["quartile"]["scimago_csv"])
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


@lru_cache(maxsize=1)
def _venue_index() -> tuple[list[str], dict[str, dict]]:
    rows = _load_table()
    names = [r["journal"] for r in rows]
    by_name = {r["journal"]: r for r in rows}
    return names, by_name


def _is_conference(venue: str, venue_type: str | None) -> bool:
    if venue_type and venue_type.lower() in ("conference", "proceedings"):
        return True
    v = (venue or "").lower()
    return any(m in v for m in CONF_MARKERS)


@lru_cache(maxsize=2048)
def _hindex_fallback(venue: str) -> dict | None:
    """Secondary signal only: OpenAlex journal h-index. Not an SJR quartile."""
    cfg = load_config()
    d = get_json(
        "https://api.openalex.org/sources",
        params={"search": venue, "per-page": 1, "mailto": cfg["contact_email"]},
        timeout=10,
        max_retries=1,
        retry_on_429=False,
    )
    results = (d or {}).get("results") or []
    if not results:
        return None
    src = results[0]
    h = (src.get("summary_stats") or {}).get("h_index")
    return {"openalex_source": src.get("display_name"), "h_index": h}


def lookup(venue: str | None, venue_type: str | None = None) -> dict:
    """Return {quartile, source, matched_venue, score, detail, scimago_url}."""
    if not venue:
        return {"quartile": "unknown", "source": "unknown", "matched_venue": None,
                "score": 0, "detail": "no venue", "scimago_url": None}

    if _is_conference(venue, venue_type):
        return {"quartile": "NA-conference", "source": "conference",
                "matched_venue": venue, "score": 100,
                "detail": "top-tier CS conference; not Scimago-ranked",
                "scimago_url": None}

    cfg = load_config()
    threshold = cfg["quartile"]["venue_match_threshold"]
    names, by_name = _venue_index()

    for n in names:
        if n.lower() == venue.strip().lower():
            row = by_name[n]
            return {"quartile": row["sjr_quartile_2023"], "source": "curated_table",
                    "matched_venue": row["journal"], "score": 100,
                    "detail": f"ISSN {row['issn_l']} (exact)", "scimago_url": row["scimago_url"]}

    match = process.extractOne(venue, names, scorer=fuzz.WRatio)
    if match and match[1] >= threshold:
        cand = match[0]
        strict = fuzz.ratio(venue.lower(), cand.lower())
        if strict >= threshold or abs(len(cand) - len(venue)) <= 6:
            row = by_name[cand]
            return {"quartile": row["sjr_quartile_2023"], "source": "curated_table",
                    "matched_venue": row["journal"], "score": int(match[1]),
                    "detail": f"ISSN {row['issn_l']}", "scimago_url": row["scimago_url"]}

    fb = _hindex_fallback(venue)
    if fb and fb.get("h_index") is not None:
        return {"quartile": "unknown", "source": "hindex_proxy",
                "matched_venue": fb["openalex_source"], "score": 0,
                "detail": f"OpenAlex h_index={fb['h_index']} (NOT an SJR quartile)",
                "scimago_url": None}

    return {"quartile": "unknown", "source": "unknown", "matched_venue": None,
            "score": 0, "detail": "not in curated table", "scimago_url": None}


def is_q1(venue: str | None, venue_type: str | None = None) -> bool:
    return lookup(venue, venue_type)["quartile"] == "Q1"
