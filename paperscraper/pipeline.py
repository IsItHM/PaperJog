"""Pipeline: the orchestrator that ties every stage together.

Stages (each independently runnable via the CLI):
    scrape   : for every theme/query in config, search -> verify -> persist to
               papers.db (deduped). Handles API throttling with pacing + retry.
    report   : (re)build the annotated bibliography from memory.
    curate   : apply config-driven relevance rules; print kept/rejected audit.
    publish  : push curated papers to the Google Sheet (OAuth).
    all      : scrape -> report -> publish  (fully hands-off).

Nothing here fabricates: papers only enter via the deterministic search+verify
path, and curation/publish only ever read what verify confirmed.
"""
from __future__ import annotations
import time

from .common import load_config
from . import search
from . import verify
from . import memory
from . import curate as curate_mod


def scrape_theme(theme_key: str, per: int = 15) -> dict:
    cfg = load_config()
    rc = cfg.get("run", {})
    pause = rc.get("per_query_pause_seconds", 2.0)
    cooldown = rc.get("empty_retry_cooldown_seconds", 20.0)
    empty_retries = rc.get("empty_retry_attempts", 1)
    theme = cfg["themes"][theme_key]
    seen_keys: set[str] = set()
    stored = 0
    empty_after_retry = 0
    for q in theme["queries"]:
        cands = search.search_all(q, per=per)
        tries = 0
        while not cands and tries < empty_retries:
            tries += 1
            print(f"    [{theme_key}] empty result -> cooldown {cooldown}s, retry", flush=True)
            time.sleep(cooldown)
            cands = search.search_all(q, per=per)
        recs = verify.verify_candidates(cands, resolve_doi=True)
        for r in recs:
            key = memory.upsert_paper(r.model_dump(), theme=theme_key)
            seen_keys.add(key)
            stored += 1
        if not recs:
            empty_after_retry += 1
        flag = "  <-- STILL EMPTY (possible throttle)" if not recs else ""
        print(f"    [{theme_key}] '{q[:55]}' -> {len(recs)} recs{flag}", flush=True)
        time.sleep(pause)
    return {"theme": theme_key, "queries": len(theme["queries"]),
            "unique_papers_touched": len(seen_keys), "empty_queries": empty_after_retry}


def scrape_all(per: int = 15) -> list[dict]:
    cfg = load_config()
    theme_pause = cfg.get("run", {}).get("per_theme_pause_seconds", 8.0)
    memory.init_db()
    out = []
    themes = list(cfg["themes"])
    for i, k in enumerate(themes):
        print(f"== THEME {k} ==", flush=True)
        out.append(scrape_theme(k, per=per))
        if i < len(themes) - 1:
            time.sleep(theme_pause)
    return out


def report() -> str:
    path = memory.write_bibliography()
    print(f"# bibliography written: {path}", flush=True)
    return str(path)


def curate_report() -> tuple[list[dict], list[tuple[dict, str]]]:
    kept, rejected = curate_mod.curate(memory.all_papers())
    print(f"# curate: {len(kept)} kept, {len(rejected)} rejected", flush=True)
    return kept, rejected


def run_all(per: int = 15, dry_run: bool = False) -> dict:
    scrape_all(per=per)
    report()
    from . import publish
    publish.push(dry_run=dry_run)
    st = memory.stats()
    print(f"# pipeline complete: {st}", flush=True)
    return st
