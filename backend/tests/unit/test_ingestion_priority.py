from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from backend.db.models import Document
from backend.ingestion.service import document_priority, processing_order


def test_document_priority_orders_legal_hierarchy() -> None:
    types = ["KEP-DJP", "PMK", None, "PP", "UU", "PER-DJP", "PERPU"]
    assert sorted(types, key=document_priority) == ["UU", "PERPU", "PP", "PMK", "PER-DJP", "KEP-DJP", None]
    assert document_priority("pojk") == document_priority("PMK")  # case-insensitive
    assert document_priority("SEOJK") > document_priority("POJK") > document_priority("PERPRES")


def test_processing_order_compiles() -> None:
    statement = select(Document.id).order_by(*processing_order())
    sql = str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "ORDER BY CASE documents.document_type WHEN 'UUD' THEN 0 WHEN 'UU' THEN 0" in sql
    assert "WHEN 'PP' THEN 1" in sql and "WHEN 'KEP-DJP' THEN 6" in sql and "ELSE 7 END" in sql
    assert "documents.status IN ('revoked', 'inactive')" in sql
    assert "documents.year DESC NULLS LAST" in sql
    assert sql.rstrip().endswith("documents.first_seen_at ASC")
