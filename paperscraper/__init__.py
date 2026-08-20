"""PaperScraper — a standalone, config-driven literature scraper.

Search academic sources (OpenAlex / Crossref / Semantic Scholar), verify papers
against hallucination (cross-source + DOI resolution), assign journal quartiles
from a Scimago table, auto-curate by config-driven relevance rules, persist to a
deduped SQLite memory, and publish to a Google Sheet.

Fully topic-agnostic: everything project-specific lives in a config YAML.
"""
__version__ = "0.1.0"
