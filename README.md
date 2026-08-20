# PaperJog

**Jog through the literature, not the busywork.** PaperJog is a standalone,
**config-driven** research-paper pipeline. Point it at *any* research topic and
it will search academic sources, verify every paper against hallucination, rank
journal quartiles from a Scimago table, auto-curate by your relevance rules, and
publish a clean, deduplicated list straight into your own Google Sheet — fully
hands-off.

No hardcoded topic. No manual copy-paste. No fabricated citations. You describe
your topic once in a config file; PaperJog does the rest.

> **License:** PaperJog is free for personal, academic, and non-commercial
> research use. Commercial use requires written permission. See [LICENSE](LICENSE).

---

## Table of contents

1. [Why PaperJog](#why-paperjog)
2. [How it works](#how-it-works)
3. [Quick start](#quick-start)
4. [Adapting it to YOUR research topic](#adapting-it-to-your-research-topic)
5. [Setting up YOUR Google Cloud (OAuth)](#setting-up-your-google-cloud-oauth)
6. [The config file, field by field](#the-config-file-field-by-field)
7. [Commands](#commands)
8. [How the quality bar works](#how-the-quality-bar-works)
9. [Project layout](#project-layout)
10. [Troubleshooting](#troubleshooting)
11. [Contributing](#contributing)
12. [License](#license)

---

## Why PaperJog

Building a literature base by hand is slow and error-prone: you search several
databases, dedupe by memory, guess which journals are "good," copy titles and
links into a spreadsheet, and hope you didn't invent a citation. PaperJog turns
that into one reproducible command:

- **Multi-source search** — queries OpenAlex, Crossref, and Semantic Scholar.
- **Anti-hallucination** — a paper is only *confirmed* if independent sources
  agree, or its DOI actually resolves. Everything else is quarantined, never
  published. PaperJog never emits a citation it did not fetch.
- **Deterministic quality ranking** — journal quartile (Q1/Q2/…) is a **table
  lookup**, never an opinion.
- **Persistent, deduplicated memory** — a local SQLite database means re-runs
  never create duplicates and your findings survive across sessions.
- **Hands-off curation** — keep only what matches your relevance rules; drop the
  off-topic false positives automatically.
- **Publish to Google Sheets** — via your own Google account (OAuth), idempotent
  so you can safely re-run any time.

## How it works

```
 search  ->   verify    ->  persist   ->  curate     ->  publish
 (APIs)     (anti-hallo)   (dedup DB)   (relevance)      (Sheets)
```

- **search** — runs every query in your config against the enabled sources.
- **verify** — clusters candidates that refer to the same paper (same DOI, or
  fuzzy-matched title + close year), then marks a cluster `confirmed` only if it
  appears in ≥2 sources **or** has a DOI that resolves via Crossref. Records are
  validated against a strict schema; malformed ones are dropped.
- **persist** — upserts confirmed papers into `memory/papers.db`, keyed by DOI
  (falling back to a normalized title). Re-storing a paper merges its theme tags
  instead of duplicating. Every action is appended to `memory/events.jsonl`.
- **curate** — applies your `curation` rules (accepted quartiles, minimum year /
  citations, relevance keywords, off-topic drop list) with zero manual input.
- **publish** — appends the curated rows to your Google Sheet, skipping any
  titles already present.

---

## Quick start

**Prerequisites:** Python 3.10+ and a Google account.

```bash
# 1. Clone
git clone https://github.com/<your-username>/PaperJog.git
cd PaperJog

# 2. Create a virtual environment and install dependencies
python -m venv .venv
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate
pip install -r requirements.txt

# 3. Create your own config from the example
cp configs/example_flood.yaml config.yaml      # macOS/Linux
# Copy-Item configs\example_flood.yaml config.yaml   # Windows PowerShell

# 4. Edit config.yaml for your topic (see the section below), then:
python -m paperscraper scrape          # search + verify + store
python -m paperscraper curate --show-rejected   # preview what will publish
python -m paperscraper publish --dry-run         # see the exact rows, write nothing
python -m paperscraper publish                   # push to your Google Sheet
```

The very first `publish` (not `--dry-run`) opens a browser once so you can grant
access to your own Google account; after that it runs silently.

Prefer a single command? `python -m paperscraper all` runs
scrape → report → publish end to end.

---

## Adapting it to YOUR research topic

Everything topic-specific lives in **one YAML file**. You never touch the code.

1. **Copy the example config** to `config.yaml` (PaperJog auto-discovers a
   `config.yaml` in the working directory; you can also pass `--config path`).

2. **Rename the project** and set your email (used only for the polite-pool
   headers that public APIs request — it gives you better rate limits):

   ```yaml
   project:
     name: MyTopic-Review
   contact_email: you@example.com
   ```

3. **Define your themes and queries.** A *theme* is just a labeled bucket of
   search strings. Replace the flood examples with yours. For a machine-learning
   fairness review, for example:

   ```yaml
   themes:
     definitions:
       label: "Fairness definitions and metrics"
       queries:
         - "algorithmic fairness definitions demographic parity equalized odds"
         - "individual fairness metric machine learning"
     mitigation:
       label: "Bias mitigation methods"
       queries:
         - "pre-processing bias mitigation fair representation learning"
         - "in-processing adversarial debiasing classifier"
         - "post-processing calibration fairness threshold"
     auditing:
       label: "Auditing and datasets"
       queries:
         - "fairness benchmark dataset audit machine learning"
         - "disparate impact measurement real-world model audit"
   ```

   Tip: write queries the way you'd type them into Google Scholar — a handful of
   strong keywords per query works best. More themes/queries = broader coverage.

4. **Tune the relevance rules** so auto-curation keeps the right papers. These
   match against each paper's **title + venue** (case-insensitive substring):

   ```yaml
   curation:
     accept_quartiles: [Q1]        # or [Q1, Q2] to widen the quality bar
     min_year: 2015                # optional recency floor (or null)
     min_citations: null           # optional impact floor (or null)
     min_relevance_hits: 1         # how many keywords must appear
     relevance_keywords:           # a paper must contain >= min_relevance_hits
       - fairness
       - bias
       - discrimination
       - equit
       - machine learning
     offtopic_keywords:            # any match here rejects the paper outright
       - fair value accounting
       - county fair
     sort: citations               # or 'year'
     max_papers: null              # cap the published set, or null for no cap
   ```

   > **Note:** the relevance check also looks at the **venue**, so a paper
   > published in a clearly on-topic journal can pass even if the title is terse.
   > Leave `relevance_keywords` empty to disable relevance filtering entirely.

5. **Point it at your Google Sheet** (see the next section for how to get the
   credentials):

   ```yaml
   publish:
     sheet_id: "YOUR_GOOGLE_SHEET_ID"     # from the sheet URL
     worksheet: Sheet1
     oauth_creds: null                    # null = use the default gspread location
     columns: [title, quartile, "", "", "", year, link]
   ```

   The `sheet_id` is the long string in your sheet's URL:
   `https://docs.google.com/spreadsheets/d/`**`THIS_PART`**`/edit`.

6. **(Optional) Extend the journal-quartile table.** Quartiles come from
   `data/scimago_sjr.csv` (columns: `journal, issn_l, sjr_quartile_2023,
   scimago_url`). Add rows for journals specific to your field so more of your
   papers get a confident Q1/Q2 ruling instead of `unknown`. Look up quartiles
   at <https://www.scimagojr.com>.

That's it — no code changes. Run the commands and your sheet fills up.

---

## Setting up YOUR Google Cloud (OAuth)

PaperJog publishes to Google Sheets using **OAuth "user" login** — you sign in
as yourself. It deliberately does **not** use service-account key files (many
organizations block their creation, and they're an extra secret to leak). You do
this once.

1. **Create/select a Google Cloud project** at
   <https://console.cloud.google.com/>.
2. **Enable the APIs**: in *APIs & Services → Library*, enable the
   **Google Sheets API** and the **Google Drive API**.
3. **Configure the OAuth consent screen** (*APIs & Services → OAuth consent
   screen*): choose **External**, give it a name, add your own Google account as
   a **Test user**. (Test mode is fine for personal use — no verification
   needed.)
4. **Create credentials**: *APIs & Services → Credentials → Create Credentials →
   OAuth client ID → Application type: Desktop app*. Download the JSON.
5. **Place the credentials.** Either:
   - rename the file to `credentials.json` and drop it in gspread's default
     location:
     - Windows: `%APPDATA%\gspread\credentials.json`
     - macOS/Linux: `~/.config/gspread/credentials.json`
   - **or** put it anywhere and set `publish.oauth_creds: "path/to/creds.json"`
     in your config.
6. **Share your Sheet** with the same Google account you'll sign in as (Editor
   access).
7. **First run:** `python -m paperscraper publish` opens a browser once. Approve
   access. A token is cached next to the credentials as `authorized_user.json`
   so every later run is silent.

> **Security:** never commit `credentials.json`, `authorized_user.json`, or any
> `*service_account*.json` / `token.json` / `.env`. PaperJog's `.gitignore`
> already blocks these, but always double-check before pushing. Your
> credentials belong to **you** — they never go in this repo.

---

## The config file, field by field

| Section | Key | Meaning |
|---|---|---|
| `project` | `name` | Label used in reports/bibliography. |
| | `contact_email` | Sent in API headers for better rate limits (public info). |
| `sources` | `openalex/crossref/semantic_scholar` | Enable/disable each source; base URLs, timeouts, retries. |
| | `semantic_scholar.api_key` | Optional S2 key (or `S2_API_KEY` env) for reliability. |
| `http` | `timeout/retries/backoff/polite_delay` | Networking behavior (retries handle rate limits). |
| `run` | `per_query_pause` / `per_theme_pause` | Pacing between requests to stay polite. |
| | `empty_retry_*` | Retry a query once after a cooldown if all sources returned empty (usually throttling, not a true zero). |
| `verification` | `title_match_threshold` | Fuzzy score (0–100) to treat two records as the same paper. |
| | `min_sources_confirmed` | How many sources must agree to *confirm* (default 2). |
| | `require_resolvable_id` | Require at least one real ID (DOI/OpenAlex/arXiv). |
| | `single_source_doi_confirms` | Accept a single-source paper if its DOI resolves. |
| `quartile` | `scimago_csv` | Path to the quartile table (relative paths resolve next to the config). |
| | `venue_match_threshold` | Fuzzy score to match a venue name to a Scimago row. |
| `curation` | `accept_quartiles` | Which quartiles are allowed through (e.g. `[Q1]`). |
| | `min_year` / `min_citations` / `max_papers` | Optional floors and cap. |
| | `relevance_keywords` / `min_relevance_hits` | Relevance gate on title + venue. |
| | `offtopic_keywords` | Any match rejects the paper. |
| | `sort` | `citations` or `year`. |
| `publish` | `sheet_id` / `worksheet` | Target Google Sheet. `null` sheet_id → dry-run. |
| | `oauth_creds` | Path to your OAuth desktop client JSON, or `null` for default. |
| | `columns` | Column layout; field name per column, `""` for a blank column. |
| `memory` | `db` / `bibliography_md` / `events_jsonl` | Where local state is stored. |
| `themes` | `<key>.label` / `<key>.queries` | Your search themes and their query lists. |

**Publishable column fields:** `title`, `quartile`, `year`, `link`, `venue`,
`cited_by`, `doi`, or `""` for an intentionally blank column.

**Config discovery order:** `--config <path>` flag → `$PAPERSCRAPER_CONFIG`
environment variable → `./config.yaml` → the shipped `configs/example_flood.yaml`.

---

## Commands

```bash
python -m paperscraper stats                    # counts in your memory DB
python -m paperscraper scrape                    # search+verify+store, all themes
python -m paperscraper scrape --theme <key>      # just one theme
python -m paperscraper report                    # (re)build the annotated bibliography
python -m paperscraper curate --show-rejected    # preview kept + why others dropped
python -m paperscraper publish --dry-run         # print rows, write nothing
python -m paperscraper publish                   # push to your Google Sheet
python -m paperscraper all                        # scrape -> report -> publish
python -m paperscraper --config other.yaml all   # use a different topic config
```

---

## How the quality bar works

- **Quartile is a lookup, not a guess.** PaperJog fuzzy-matches each paper's
  venue against `data/scimago_sjr.csv`. A match yields the recorded quartile and
  a Scimago link; no match yields `unknown` (never a fabricated Q1).
- **Conferences are flagged, not promoted.** Venues like CVPR/NeurIPS/ICLR are
  labeled `NA-conference` because Scimago does not quartile them — they're
  surfaced separately rather than silently called Q1.
- **Confirmation before publication.** Only `confirmed` papers are eligible for
  curation. A paper is confirmed by cross-source agreement or a resolving DOI.
- **Curation is the final, hands-off gate.** Even confirmed Q1 papers are
  dropped if they fail your relevance keywords or hit an off-topic term.

---

## Project layout

```
paperscraper/                the Python package
  common.py                  config discovery + resilient HTTP (retry/backoff)
  search.py                  OpenAlex / Crossref / Semantic Scholar fetchers
  verify.py                  clustering + cross-source/DOI confirmation (schema)
  quartile.py                Scimago table lookup (+ h-index fallback signal)
  memory.py                  SQLite dedup store + events log + bibliography
  curate.py                  config-driven, hands-off relevance filtering
  publish.py                 Google Sheets push (OAuth), config-driven columns
  pipeline.py                orchestrator (scrape/report/curate/publish/all)
  __main__.py                the CLI
configs/example_flood.yaml   fully documented example config
data/scimago_sjr.csv         Scimago quartile table (public journal data)
memory/                      local runtime state (gitignored)
output/                      generated reports (gitignored)
requirements.txt             dependencies
LICENSE                      non-commercial research license
```

---

## Troubleshooting

- **`ModuleNotFoundError: gspread`** — you're not in the virtual environment
  where you `pip install`-ed requirements. Activate it and reinstall.
- **All queries return 0 for a whole theme** — usually API throttling, not a
  real zero. PaperJog already cools down and retries once; if it persists, add
  an `S2_API_KEY`, raise the pauses in `run:`, or run fewer themes at a time.
- **Papers show `quartile: unknown`** — the venue isn't in `data/scimago_sjr.csv`
  or the fuzzy match failed. Add the journal to the CSV (see step 6 above).
- **`publish` writes 0 new rows** — those titles already exist in the sheet
  (publishing is idempotent). Working as intended.
- **Browser doesn't open / auth loops** — delete the cached
  `authorized_user.json` and run `publish` again to re-authorize.
- **Unicode errors on Windows consoles** — run with
  `$env:PYTHONIOENCODING="utf-8"` before the command.

---

## Contributing

Contributions are very welcome — new source adapters, more publish targets,
extra quartile tables, better relevance heuristics, tests, docs. Please open an
issue to discuss substantial changes first. By contributing you agree to the
contribution terms in the [LICENSE](LICENSE).

Good first issues to consider:
- add a Google Docs / Notion / CSV publish target
- ship quartile tables for more research fields
- add a `--since`/date-window filter to search

## License

PaperJog is released under the **PaperJog Non-Commercial Research License** —
free for personal, academic, and non-commercial research use; **commercial use
requires written permission**. Copyright © 2026 Hamim Mahmud. See
[LICENSE](LICENSE) for the full terms.
