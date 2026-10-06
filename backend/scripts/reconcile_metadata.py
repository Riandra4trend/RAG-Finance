"""Reconcile regulation metadata across sources (a dry run unless --apply).

    python -m backend.scripts.reconcile_metadata                      # report what would change
    python -m backend.scripts.reconcile_metadata --apply              # write it
    python -m backend.scripts.reconcile_metadata --only status duplicates

Checks (each idempotent: after --apply a second run finds nothing to change):

    tags        A copy of a regulation without tax categories (tags.jenis_pajak missing or [],
                e.g. the JDIH Kemenkeu copy of a DJP rule) takes those of its other copies,
                plus the curated corrections (repository.TAX_TYPE_CORRECTIONS). Ingestion
                does the same at the end of every job.
    status      A copy marked active although the regulation is revoked: another copy says so
                officially, a copy's history says "dicabut dengan" (revoked_by), or a current
                regulation revokes it in full (revokes, from its metadata or closing
                provisions). The copy takes the revoked status, with the evidence as basis.
    duplicates  A copy with 0 chunks whose processing finished while another copy of the same
                regulation in the same domain is indexed: deleted (uploads are never touched).
                Relations pointing at it are re-linked to the remaining copy.
    identity    Report only: regulation keys whose type disagrees with the type label or the
                title (PP 20/2026 stored as PERPRES:20:2026), PP/Perpres pairs of one number and
                year with the same subject, and tax-looking documents in the finance domain.
"""

import argparse
import asyncio
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, select, update

from backend.db.models import Document, DocumentRelation, Source
from backend.db.session import get_database
from backend.ingestion import repository
from backend.ingestion import status as st
from backend.ingestion.legal_metadata import (
    SOURCE_TYPE_HINTS,
    find_regulation_refs,
    normalize_number,
    normalize_type,
)

CHECKS = ("tags", "status", "duplicates", "identity")
# Status bases derived by reconciliation rather than published by a source.
INFERRED_MARKERS = ("(salinan dari sumber lain)", "(berdasarkan ketentuan penutup)", "(berdasarkan riwayat peraturan)")
# Processing is over for these: a 0-chunk copy in any other state may still be indexed.
FINISHED_CRAWL_STATUSES = ("completed", "skipped", "failed", "removed")
# Types a regulation is easily filed under by mistake (same number and year, same subject).
CONFUSABLE_TYPES = frozenset({"PP", "PERPRES"})
# Type labels compared with the key's type (other sources' labels are too loose: SEBI vs PBI).
STATUTE_TYPES = frozenset({"UU", "PERPU", "PP", "PERPRES", "KEPPRES", "INPRES", "PMK", "KMK"})
# DJP / customs / fiscal-policy units in a Ministry of Finance number (16/PMK.03/2010).
_TAX_UNIT_NUMBER = re.compile(r"/(?:PMK|KMK)\.0*(?:3|4|10|11)/", re.IGNORECASE)
_TAX_TITLE = re.compile(
    r"\b(?:pajak|perpajakan|ppn|pph|ppnbm|bea\s+masuk|bea\s+keluar|cukai|kepabeanan|bea\s+meterai|fiskal)\b",
    re.IGNORECASE,
)


@dataclass
class DocRow:
    id: uuid.UUID
    regulation_key: str | None
    domain: str
    status: str
    status_basis: str | None
    chunk_count: int
    crawl_status: str
    title: str
    source_key: str
    source_type: str = "official"
    authority: float = 0.0
    document_number: str | None = None
    regulation_type: str | None = None
    year: int | None = None
    processing_error: str | None = None
    tags: dict[str, Any] = field(default_factory=dict)


@dataclass
class RelationRow:
    document_id: uuid.UUID  # the document the relation was recorded on
    relation_type: str
    target_reference: str
    target_regulation_key: str | None
    origin: str = "source_metadata"


@dataclass
class Change:
    document: DocRow
    field: str  # "tags", "status" or "delete"
    old: Any
    new: Any
    reason: str
    status_basis: str | None = None  # the new basis of a status change


@dataclass
class Issue:
    document: DocRow
    message: str


def is_inferred(basis: str | None) -> bool:
    return bool(basis) and any(marker in basis for marker in INFERRED_MARKERS)


def tag_changes(documents: list[DocRow]) -> list[Change]:
    """Tax categories to inherit by regulation key (``repository.reconciled_tax_types``)."""
    by_id = {document.id: document for document in documents}
    keyed = [(document.id, document.regulation_key, document.tags) for document in documents if document.regulation_key]
    changes = []
    for document_id, tags in repository.reconciled_tax_types(keyed).items():
        document = by_id[document_id]
        inherited = bool(tags.get(repository.TAX_TYPES_INHERITED_TAG))
        changes.append(
            Change(
                document, "tags",
                old=(document.tags or {}).get(repository.TAX_TYPES_TAG),
                new=tags,
                reason="from the other copies" if inherited else "correction",
            )
        )
    return changes


def status_changes(documents: list[DocRow], relations: list[RelationRow]) -> list[Change]:
    """Active copies of revoked regulations, with the strongest evidence of the revocation."""
    by_id = {document.id: document for document in documents}
    by_key: dict[str, list[DocRow]] = defaultdict(list)
    for document in documents:
        if document.regulation_key:
            by_key[document.regulation_key].append(document)
    revoked_by: dict[str, list[RelationRow]] = defaultdict(list)  # regulation key -> its "dicabut dengan"
    revokers: dict[str, list[tuple[RelationRow, DocRow]]] = defaultdict(list)  # target key -> who revokes it
    for relation in relations:
        holder = by_id.get(relation.document_id)
        if holder is None or not holder.regulation_key:
            continue
        if relation.relation_type == "revoked_by":
            revoked_by[holder.regulation_key].append(relation)
        elif relation.relation_type == "revokes" and relation.target_regulation_key:
            revokers[relation.target_regulation_key].append((relation, holder))

    changes = []
    for document in documents:
        key = document.regulation_key
        if document.status != st.ACTIVE or not key:
            continue
        siblings = sorted(
            (
                other for other in by_key[key]
                if other.id != document.id and st.is_historical(other.status) and not is_inferred(other.status_basis)
            ),
            key=lambda other: other.authority,
            reverse=True,
        )
        current_revokers = [
            (relation, holder) for relation, holder in revokers.get(key, [])
            if holder.regulation_key != key and not st.is_historical(holder.status)
            and (holder.year is None or document.year is None or holder.year >= document.year)
        ]
        if siblings:
            other = siblings[0]
            status, basis = other.status, f"{other.status_basis or st.label(other.status)} (salinan dari sumber lain)"
            reason = f"copy {other.source_key} is {other.status} ({other.status_basis or 'no basis'})"
        elif revoked_by.get(key):
            relation = revoked_by[key][0]
            status, basis = st.REVOKED, f"Dicabut oleh {relation.target_reference} (berdasarkan riwayat peraturan)"
            reason = f"history: dicabut dengan {relation.target_reference}"
        elif current_revokers:
            relation, holder = current_revokers[0]
            by = holder.document_number or holder.title
            status, basis = st.REVOKED, f"Dicabut oleh {by} (berdasarkan ketentuan penutup)"
            reason = f"{holder.regulation_key} revokes it ({relation.origin})"
        else:
            continue
        changes.append(Change(document, "status", old=document.status, new=status, reason=reason, status_basis=basis))
    return changes


def duplicate_deletions(documents: list[DocRow]) -> list[Change]:
    """0-chunk copies (processing finished) of a regulation indexed by another copy in the same domain."""
    indexed: dict[tuple[str, str], list[DocRow]] = defaultdict(list)
    for document in documents:
        if document.regulation_key and document.chunk_count > 0:
            indexed[(document.regulation_key, document.domain)].append(document)
    changes = []
    for document in documents:
        if (
            not document.regulation_key
            or document.chunk_count > 0
            or document.crawl_status not in FINISHED_CRAWL_STATUSES
            or document.source_type == "upload"
        ):
            continue
        copies = indexed.get((document.regulation_key, document.domain))
        if not copies:
            continue
        best = max(copies, key=lambda copy: copy.chunk_count)
        error = f", error: {document.processing_error[:120]}" if document.processing_error else ""
        changes.append(
            Change(
                document, "delete", old=document.crawl_status, new=None,
                reason=f"indexed copy {best.source_key} ({best.chunk_count} chunks){error}",
            )
        )
    return changes


def _split_key(key: str) -> tuple[str, str, str]:
    doc_type, rest = key.split(":", 1)
    number, year = rest.rsplit(":", 1)
    return doc_type, number, year


def _label_type(label: str | None) -> str | None:
    if not label:
        return None
    return normalize_type(label) or SOURCE_TYPE_HINTS.get(" ".join(label.split()).lower())


def _subject_words(title: str) -> set[str]:
    subject = re.split(r"\btentang\b", title, maxsplit=1, flags=re.IGNORECASE)[-1]
    return {word for word in re.findall(r"[a-z]{4,}", subject.lower())}


def identity_issues(documents: list[DocRow]) -> list[Issue]:
    """Regulation keys whose document type looks wrong (report only)."""
    issues = []
    by_number: dict[tuple[str, str, str], list[DocRow]] = defaultdict(list)
    for document in documents:
        if not document.regulation_key:
            continue
        doc_type, number, year = _split_key(document.regulation_key)
        by_number[(number, year, document.domain)].append(document)
        label = _label_type(document.regulation_type)
        if label and label != doc_type and {label, doc_type} <= STATUTE_TYPES:
            issues.append(Issue(document, f"type label '{document.regulation_type}' means {label}"))
        # The title names this number and year under another type only (not also its own).
        named = [
            ref for ref in find_regulation_refs(document.title, include_aliases=False)
            if normalize_number(ref.number) == number and str(ref.year or "") == year
        ]
        if named and all(ref.doc_type != doc_type for ref in named):
            issues.append(Issue(document, f"title names {named[0].key}"))
    for group in by_number.values():
        types = {_split_key(document.regulation_key or "")[0]: document for document in group}
        if CONFUSABLE_TYPES <= set(types):
            first, second = (types[name] for name in sorted(CONFUSABLE_TYPES))
            words_a, words_b = _subject_words(first.title), _subject_words(second.title)
            if words_a and words_b and len(words_a & words_b) / len(words_a | words_b) >= 0.5:
                issues.append(
                    Issue(first, f"same subject as {second.regulation_key} ({second.source_key}): one type is wrong")
                )
    return issues


def domain_issues(documents: list[DocRow]) -> list[Issue]:
    """Tax-looking documents in the finance domain (report only)."""
    issues = []
    for document in documents:
        if document.domain != "finance":
            continue
        if document.document_number and _TAX_UNIT_NUMBER.search(document.document_number):
            issues.append(Issue(document, f"tax unit number {document.document_number}"))
        elif _TAX_TITLE.search(document.title):
            issues.append(Issue(document, "tax words in the title"))
    return issues


async def load(session: Any) -> tuple[list[DocRow], list[RelationRow]]:
    rows = await session.execute(
        select(
            Document.id, Document.regulation_key, Document.domain, Document.status, Document.status_basis,
            Document.chunk_count, Document.crawl_status, Document.title, Source.key.label("source_key"),
            Source.source_type, Source.authority_score.label("authority"), Document.document_number,
            Document.regulation_type, Document.year, Document.processing_error, Document.tags,
        ).join(Source, Source.id == Document.source_id)
    )
    documents = [DocRow(**row._mapping) for row in rows.all()]
    relation_rows = await session.execute(
        select(
            DocumentRelation.document_id, DocumentRelation.relation_type, DocumentRelation.target_reference,
            DocumentRelation.target_regulation_key, DocumentRelation.origin,
        ).where(DocumentRelation.relation_type.in_(("revokes", "revoked_by")))
    )
    return documents, [RelationRow(**row._mapping) for row in relation_rows.all()]


async def apply_changes(session: Any, changes: list[Change]) -> None:
    for change in changes:
        statement = update(Document).where(Document.id == change.document.id)
        if change.field == "tags":
            await session.execute(statement.values(tags=change.new))
        elif change.field == "status":
            await session.execute(statement.values(status=change.new, status_basis=change.status_basis))
    deletions = [change.document.id for change in changes if change.field == "delete"]
    if deletions:
        await session.execute(delete(Document).where(Document.id.in_(deletions)))
    await session.commit()


def _describe(document: DocRow) -> str:
    return f"{document.regulation_key or '-':20} {document.source_key:16} {document.domain:8}"


def print_changes(title: str, changes: list[Change]) -> None:
    print(f"\n== {title}: {len(changes)}")
    for change in changes:
        if change.field == "tags":
            new = change.new.get(repository.TAX_TYPES_TAG)
            print(f"  {_describe(change.document)} jenis_pajak {change.old} -> {new} ({change.reason})")
        elif change.field == "status":
            print(f"  {_describe(change.document)} {change.old} -> {change.new}: {change.reason}")
        else:
            print(f"  {_describe(change.document)} delete ({change.old}, 0 chunks): {change.reason}")


def print_issues(title: str, issues: list[Issue]) -> None:
    print(f"\n== {title}: {len(issues)}")
    for issue in issues:
        print(f"  {_describe(issue.document)} {issue.message} | {issue.document.title[:90]}")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="Write the changes (default: report only)")
    parser.add_argument("--only", nargs="+", choices=CHECKS, default=list(CHECKS))
    args = parser.parse_args()

    database = get_database()
    async with database.session() as session:
        documents, relations = await load(session)
        changes: list[Change] = []
        if "tags" in args.only:
            found = tag_changes(documents)
            print_changes("tags: jenis_pajak by regulation key", found)
            changes += found
        if "status" in args.only:
            found = status_changes(documents, relations)
            print_changes("status: active copies of revoked regulations", found)
            changes += found
        if "duplicates" in args.only:
            found = duplicate_deletions(documents)
            print_changes("duplicates: 0-chunk copies of indexed regulations", found)
            changes += found
        if "identity" in args.only:
            print_issues("identity (report only): regulation type looks wrong", identity_issues(documents))
            print_issues("domain (report only): tax-looking documents in finance", domain_issues(documents))

        print(f"\n{len(documents)} documents, {len(relations)} revocation relations checked.")
        if not changes:
            print("Nothing to change.")
        elif not args.apply:
            print(f"Dry run: {len(changes)} changes not written. Re-run with --apply to write them.")
        else:
            await apply_changes(session, changes)
            # Re-link relations that pointed at deleted copies; re-derive inferred statuses.
            summary = await repository.reconcile(session)
            print(f"Applied {len(changes)} changes; reconcile: {summary}")
    await database.dispose()


if __name__ == "__main__":
    asyncio.run(main())
