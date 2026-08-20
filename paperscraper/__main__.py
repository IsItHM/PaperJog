"""PaperScraper CLI.

Examples (run from the repo root):
    python -m paperscraper stats
    python -m paperscraper scrape --theme stage4_segmentation
    python -m paperscraper scrape                       # all themes
    python -m paperscraper report
    python -m paperscraper curate                       # audit kept/rejected
    python -m paperscraper publish --dry-run
    python -m paperscraper publish                      # push to sheet (OAuth)
    python -m paperscraper all                          # scrape->report->publish

    # use a different topic config:
    python -m paperscraper --config configs/example_flood.yaml all
"""
from __future__ import annotations
import argparse
import json
import sys

from . import common


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    ap = argparse.ArgumentParser(prog="paperscraper")
    ap.add_argument("--config", help="path to a config YAML (overrides discovery)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("stats", help="print memory stats")

    sp = sub.add_parser("scrape", help="search+verify+persist for theme(s)")
    sp.add_argument("--theme", default=None, help="one theme key; omit for ALL themes")
    sp.add_argument("--per", type=int, default=15, help="results per source per query")

    sub.add_parser("report", help="rebuild the annotated bibliography from memory")

    cp = sub.add_parser("curate", help="apply relevance rules; print audit")
    cp.add_argument("--show-rejected", action="store_true", help="list rejected + reasons")

    pp = sub.add_parser("publish", help="push curated papers to the Google Sheet")
    pp.add_argument("--dry-run", action="store_true", help="print rows, don't write")

    ap_all = sub.add_parser("all", help="scrape -> report -> publish (hands-off)")
    ap_all.add_argument("--per", type=int, default=15)
    ap_all.add_argument("--dry-run", action="store_true")

    a = ap.parse_args(argv)

    if a.config:
        common.set_config_path(a.config)

    # Import after config is set so path-resolving code sees the right config.
    from . import memory, pipeline, curate as curate_mod

    if a.cmd == "stats":
        print(json.dumps(memory.stats(), indent=1))
        return 0
    if a.cmd == "scrape":
        if a.theme:
            print(pipeline.scrape_theme(a.theme, per=a.per))
        else:
            for r in pipeline.scrape_all(per=a.per):
                print(r)
        pipeline.report()
        return 0
    if a.cmd == "report":
        pipeline.report()
        return 0
    if a.cmd == "curate":
        kept, rejected = curate_mod.curate(memory.all_papers())
        print(f"# kept={len(kept)}  rejected={len(rejected)}")
        for p in kept:
            print(f"  KEEP  [{p.get('quartile')}] {p.get('title')}")
        if a.show_rejected:
            for p, reason in rejected:
                print(f"  DROP  ({reason}) {p.get('title')}")
        return 0
    if a.cmd == "publish":
        from . import publish
        return publish.push(dry_run=a.dry_run)
    if a.cmd == "all":
        pipeline.run_all(per=a.per, dry_run=a.dry_run)
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
