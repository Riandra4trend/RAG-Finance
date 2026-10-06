"""Word document frequencies per knowledge domain, for choosing full-text concepts.

Full-text search should never *require* a word found in most chunks of a domain ("pajak" is
in 88% of the tax chunks, "barang" in 26%): query understanding marks such concepts optional
(KEYWORD_HIGH_DF_RATIO) and orders the others from the rarest. The counts come from
Postgres ``ts_stat`` over each domain's indexed chunks (about 40 s per domain); run this after
each ingestion. Without the file a small built-in list is used (lexicon.HIGH_DF_WORDS).

    python -m backend.scripts.build_lexeme_stats
        Write LEXEME_STATS_PATH for every domain.

    python -m backend.scripts.build_lexeme_stats --domain tax --min-ndoc 5 --out /app/data/lexeme_df.json

    python -m backend.scripts.build_lexeme_stats --stem-fixture backend/tests/fixtures/stem_parity.json
        Write the Postgres ``indonesian_stem`` lexeme of every word of the glossary and of the
        evaluation questions: the unit tests check that lexicon.stem() agrees with it.
"""

import argparse
import asyncio
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text

from backend.config.settings import get_settings
from backend.db.fts import validate_regconfig
from backend.db.session import get_database
from backend.domains import DOMAINS
from backend.logging.structured import configure_logging
from backend.retrieval import glossary

# The chunks full-text search sees (retrieval.search._filter_sql without per-request filters).
_DOMAIN_CHUNKS = """
    SELECT dc.search_vector FROM document_chunks dc
    JOIN documents d ON d.id = dc.document_id
    JOIN sources s ON s.id = d.source_id
    WHERE d.domain = '{domain}' AND d.crawl_status <> 'removed' AND s.enabled
"""
_COUNT = """
    SELECT count(*) FROM document_chunks dc
    JOIN documents d ON d.id = dc.document_id
    JOIN sources s ON s.id = d.source_id
    WHERE d.domain = :domain AND d.crawl_status <> 'removed' AND s.enabled
"""
_SAFE_DOMAIN = re.compile(r"^[a-z_]+$")
_WORD = re.compile(r"[a-z]+")


async def build_stats(domains: list[str], *, min_ndoc: int) -> dict:
    """{"version", "built_at", "fts_config", "min_ndoc", "domains": {domain: {"chunks", "lexemes"}}}."""
    settings = get_settings()
    config = validate_regconfig(settings.fts_config)
    result: dict = {
        "version": 1,
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "fts_config": config,
        "min_ndoc": min_ndoc,
        "domains": {},
    }
    async with get_database().session() as session:
        for domain in domains:
            if domain not in DOMAINS or not _SAFE_DOMAIN.match(domain):  # interpolated into ts_stat's query
                raise SystemExit(f"Unknown domain '{domain}'.")
            started = time.perf_counter()
            chunks = (await session.execute(text(_COUNT), {"domain": domain})).scalar_one()
            rows = await session.execute(
                text("SELECT word, ndoc FROM ts_stat(:query) WHERE ndoc >= :min_ndoc"),
                {"query": _DOMAIN_CHUNKS.format(domain=domain), "min_ndoc": min_ndoc},
            )
            lexemes = {row.word: int(row.ndoc) for row in rows}
            result["domains"][domain] = {"chunks": int(chunks), "lexemes": lexemes}
            print(f"{domain}: {chunks} chunks, {len(lexemes)} lexemes in >= {min_ndoc} chunks "
                  f"({time.perf_counter() - started:.1f} s)")
    return result


async def build_stem_fixture() -> dict[str, str]:
    """{word: Postgres lexeme} for the glossary's words and the evaluation questions' words."""
    words: set[str] = set()
    vocabulary = [
        *glossary.STOPWORDS, *glossary.TRIGGER_ONLY,
        *(term for domain in glossary.DOMAIN_SYNONYMS for canonical, variants in
          glossary.synonyms_for(domain).items() for term in (canonical, *variants)),
        *(hint for hints in glossary.DOMAIN_HINTS.values() for hint in hints),
    ]
    for term in vocabulary:
        words.update(_WORD.findall(term.lower()))
    for dataset in Path("backend/evaluation").glob("dataset*.jsonl"):
        for line in dataset.read_text(encoding="utf-8").splitlines():
            if line.strip():
                words.update(_WORD.findall(json.loads(line)["question"].lower()))
    async with get_database().session() as session:
        rows = await session.execute(
            text("SELECT w, (ts_lexize('indonesian_stem', w))[1] AS lexeme FROM unnest(CAST(:words AS text[])) AS w"),
            {"words": sorted(words)},
        )
        return {row.w: row.lexeme for row in rows if row.lexeme}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    temporary.replace(path)  # readers never see a half-written file


async def run(args: argparse.Namespace) -> None:
    if args.stem_fixture:
        fixture = await build_stem_fixture()
        _write(Path(args.stem_fixture), fixture)
        print(f"{len(fixture)} words -> {args.stem_fixture}")
        return
    stats = await build_stats(args.domain or list(DOMAINS), min_ndoc=args.min_ndoc)
    out = Path(args.out or get_settings().lexeme_stats_file)
    _write(out, stats)
    print(f"-> {out}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--domain", action="append", help="domain to count (repeatable; default: all)")
    parser.add_argument("--out", help="output file (default: LEXEME_STATS_PATH)")
    parser.add_argument("--min-ndoc", type=int, default=3, help="leave out lexemes found in fewer chunks (rare)")
    parser.add_argument("--stem-fixture", help="write the stem parity fixture to this file instead")
    args = parser.parse_args()
    configure_logging(get_settings().log_level)
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
