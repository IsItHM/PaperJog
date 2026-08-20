"""Search: query OpenAlex / Crossref / Semantic Scholar for a text query.

Returns a normalized list of *candidate* records. This tool makes NO judgement
about quality, relevance, or quartile -- it only fetches raw metadata. That
separation is deliberate: nothing downstream fabricates citations because the
records only ever come from this deterministic fetcher.

Normalized candidate schema (dict):
    title, year, venue, venue_type, doi, source, source_id, oa_url,
    landing_url, cited_by
"""
from __future__ import annotations

from .common import load_config, get_json


def _norm_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    d = doi.strip().lower()
    for pfx in ("https://doi.org/", "http://doi.org/", "doi:"):
        if d.startswith(pfx):
            d = d[len(pfx):]
    return d or None


def search_openalex(query: str, per: int) -> list[dict]:
    cfg = load_config()
    scfg = cfg["sources"]["openalex"]
    if not scfg["enabled"]:
        return []
    url = scfg["base_url"]
    d = get_json(
        url,
        params={"search": query, "per-page": per, "mailto": cfg["contact_email"]},
        timeout=scfg.get("timeout_seconds", 20) if scfg.get("fail_fast") else None,
        max_retries=scfg.get("max_retries", 2) if scfg.get("fail_fast") else None,
        retry_on_429=False,  # OpenAlex paid-budget 429 won't clear this run
    )
    out = []
    for w in (d or {}).get("results", []):
        loc = w.get("primary_location") or {}
        src = loc.get("source") or {}
        out.append({
            "title": w.get("display_name"),
            "year": w.get("publication_year"),
            "venue": src.get("display_name"),
            "venue_type": src.get("type"),
            "doi": _norm_doi(w.get("doi")),
            "source": "openalex",
            "source_id": w.get("id"),
            "oa_url": (w.get("open_access") or {}).get("oa_url"),
            "landing_url": loc.get("landing_page_url"),
            "cited_by": w.get("cited_by_count"),
        })
    return out


def search_crossref(query: str, rows: int) -> list[dict]:
    cfg = load_config()
    if not cfg["sources"]["crossref"]["enabled"]:
        return []
    url = cfg["sources"]["crossref"]["base_url"]
    d = get_json(url, params={
        "query.bibliographic": query, "rows": rows,
        "mailto": cfg["contact_email"],
    })
    out = []
    for it in (d or {}).get("message", {}).get("items", []):
        title = (it.get("title") or [None])[0]
        venue = (it.get("container-title") or [None])[0]
        year = None
        for key in ("published-print", "published-online", "published", "issued"):
            parts = (it.get(key) or {}).get("date-parts")
            if parts and parts[0] and parts[0][0]:
                year = parts[0][0]
                break
        out.append({
            "title": title,
            "year": year,
            "venue": venue,
            "venue_type": it.get("type"),
            "doi": _norm_doi(it.get("DOI")),
            "source": "crossref",
            "source_id": it.get("DOI"),
            "oa_url": None,
            "landing_url": it.get("URL"),
            "cited_by": it.get("is-referenced-by-count"),
        })
    return out


def search_semantic_scholar(query: str, per: int) -> list[dict]:
    cfg = load_config()
    scfg = cfg["sources"]["semantic_scholar"]
    if not scfg["enabled"]:
        return []
    import os
    api_key = scfg.get("api_key") or os.environ.get("S2_API_KEY")
    headers = {"x-api-key": api_key} if api_key else None
    d = get_json(
        scfg["base_url"],
        params={"query": query, "limit": min(per, 100), "fields": scfg["fields"]},
        timeout=scfg.get("timeout_seconds", 15) if scfg.get("fail_fast") else None,
        max_retries=scfg.get("max_retries", 2) if scfg.get("fail_fast") else None,
        headers=headers,
        retry_on_429=bool(api_key),  # only worth retrying if authenticated
    )
    out = []
    for p in (d or {}).get("data", []):
        ext = p.get("externalIds") or {}
        oa = p.get("openAccessPdf") or {}
        out.append({
            "title": p.get("title"),
            "year": p.get("year"),
            "venue": p.get("venue"),
            "venue_type": None,
            "doi": _norm_doi(ext.get("DOI")),
            "source": "semantic_scholar",
            "source_id": ext.get("DOI") or ext.get("ArXiv") or p.get("paperId"),
            "oa_url": oa.get("url"),
            "landing_url": (f"https://doi.org/{ext['DOI']}" if ext.get("DOI") else None),
            "cited_by": p.get("citationCount"),
        })
    return out


def search_all(query: str, per: int | None = None) -> list[dict]:
    cfg = load_config()
    per_oa = per or cfg["sources"]["openalex"]["per_page"]
    rows_cr = per or cfg["sources"]["crossref"]["rows"]
    results: list[dict] = []
    results += search_openalex(query, per_oa)
    results += search_crossref(query, rows_cr)
    results += search_semantic_scholar(query, per or 10)
    return [r for r in results if r.get("title")]
