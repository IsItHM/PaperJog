"""Publish: push curated paper records to a Google Sheet via OAuth.

Reads config (memory.db -> curate -> rows) and appends rows to the configured
sheet, skipping titles already present (idempotent, safe to re-run).

Auth uses OAuth *user* login (gspread.oauth), NOT a service-account key file --
service-account key creation is blocked by common org policies. On first run a
browser opens once; the token is cached (authorized_user.json) for silent reuse.

Column layout is config-driven (publish.columns): a list where each entry is one
of the field names {title, quartile, year, link, venue, cited_by, doi} or the
literal "" for an intentionally blank column.
"""
from __future__ import annotations
import io
import sys

from .common import load_config
from . import memory
from . import curate as curate_mod

# Force UTF-8 stdout/stderr so fancy hyphens/apostrophes in titles don't crash
# on Windows cp1252 consoles.
try:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", newline="")
except Exception:
    pass


def _access_link(p: dict) -> str:
    if p.get("oa_url"):
        return p["oa_url"]
    if p.get("doi"):
        return f"https://doi.org/{p['doi']}"
    if p.get("landing_url"):
        return p["landing_url"]
    return ""


def _field(p: dict, name: str) -> str:
    name = (name or "").strip().lower()
    if name in ("", None):
        return ""
    if name == "title":
        return p.get("title") or ""
    if name == "quartile":
        return p.get("quartile") or ""
    if name == "year":
        return "" if p.get("year") in (None, "None") else str(p.get("year"))
    if name == "link":
        return _access_link(p)
    if name == "venue":
        return p.get("venue") or ""
    if name == "cited_by":
        return str(p.get("cited_by") or 0)
    if name == "doi":
        return p.get("doi") or ""
    return ""


def build_rows(papers: list[dict]) -> list[list[str]]:
    cfg = load_config()
    columns = cfg.get("publish", {}).get("columns",
                                         ["title", "quartile", "", "", "", "year", "link"])
    return [[_field(p, c) for c in columns] for p in papers]


def get_curated_rows() -> tuple[list[dict], list[list[str]]]:
    kept, _ = curate_mod.curate(memory.all_papers())
    return kept, build_rows(kept)


def push(dry_run: bool = False) -> int:
    """Curate stored papers and append them to the configured Google Sheet."""
    cfg = load_config()
    pub = cfg.get("publish", {})
    sheet_id = pub.get("sheet_id")
    worksheet = pub.get("worksheet", "Sheet1")
    oauth_creds = pub.get("oauth_creds")  # None -> gspread default location

    kept, rows = get_curated_rows()
    print(f"# curated {len(kept)} paper(s) for publishing", file=sys.stderr)

    if dry_run or not sheet_id:
        if not sheet_id and not dry_run:
            print("# no publish.sheet_id in config -> dry run only", file=sys.stderr)
        for r in rows:
            print("\t".join(r))
        return 0

    import gspread
    if oauth_creds:
        from pathlib import Path as _P
        gc = gspread.oauth(
            credentials_filename=oauth_creds,
            authorized_user_filename=str(_P(oauth_creds).with_name("authorized_user.json")),
        )
    else:
        gc = gspread.oauth()

    sh = gc.open_by_key(sheet_id)
    ws = sh.worksheet(worksheet)

    # Idempotency: skip rows whose title (assumed first column) already exists.
    existing = ws.get_all_values()
    existing_titles = {r[0].strip().lower() for r in existing[1:] if r and r[0].strip()}
    new_rows = [r for r in rows if r and r[0].strip().lower() not in existing_titles]
    print(f"# sheet has {len(existing_titles)} titled rows; appending "
          f"{len(new_rows)} new (skipping {len(rows) - len(new_rows)} dupes)",
          file=sys.stderr)

    if new_rows:
        ws.append_rows(new_rows, value_input_option="USER_ENTERED")
    memory.log_event("publish", {"appended": len(new_rows), "sheet_id": sheet_id})
    print(f"# done: wrote {len(new_rows)} rows", file=sys.stderr)
    return 0
