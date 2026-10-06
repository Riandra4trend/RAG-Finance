"""Per-embedding-model vector indexes.

``chunk_embeddings.embedding`` is dimension-agnostic. Each embedding model gets a partial
HNSW *expression* index over ``embedding::vector(<dim>)`` restricted to its
``model_key``. This lets a new model be indexed side by side with the old one (no
migration, no downtime) and lets queries use the matching index via the same cast.

pgvector limits HNSW to 2,000 dimensions for ``vector`` and 4,000 for ``halfvec``;
beyond that, search falls back to an exact (sequential) scan.

Recall under metadata filters: one index per model covers every domain, so a domain-filtered
search depends on pgvector's iterative scans (0.8+) to walk past the other domains' rows;
``search.vector_search`` raises ``hnsw.ef_search``, over-fetches and re-sorts exactly. If
recall@40 against an exact scan still stays below about 0.9 with that, the next steps are one
partial index per (model_key, domain), which needs a ``domain`` column on ``chunk_embeddings``,
or rebuilding the index ``WITH (m = 32, ef_construction = 200)`` (about twice the size).
"""

import hashlib
import re
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models import EmbeddingModelRecord, utcnow

_SAFE_KEY = re.compile(r"^[A-Za-z0-9_.:/@+-]{1,255}$")

# pgvector accepts hnsw.ef_search from 1 to 1000.
HNSW_MAX_EF_SEARCH = 1000
# A filtered iterative scan stops after visiting this many tuples (pgvector's default: 20,000).
HNSW_MAX_SCAN_TUPLES = 50_000

# Whether the server's pgvector has iterative scans; checked once per process (one server).
_iterative_scans: bool | None = None


@dataclass(frozen=True)
class VectorIndexSpec:
    model_key: str
    dimension: int

    def __post_init__(self) -> None:
        if not _SAFE_KEY.match(self.model_key):
            raise ValueError(f"Unsafe embedding model key: {self.model_key!r}")
        if not 1 <= self.dimension <= 16000:
            raise ValueError(f"Unsupported embedding dimension: {self.dimension}")

    @property
    def vector_type(self) -> str:
        return "vector" if self.dimension <= 2000 else "halfvec"

    @property
    def index_type(self) -> str:
        return "hnsw" if self.dimension <= 4000 else "exact"

    @property
    def index_name(self) -> str:
        digest = hashlib.sha1(self.model_key.encode()).hexdigest()[:12]
        return f"ix_chunk_embeddings_hnsw_{digest}"

    @property
    def model_key_literal(self) -> str:
        return "'" + self.model_key.replace("'", "''") + "'"

    def cast(self, expression: str) -> str:
        return f"({expression})::{self.vector_type}({self.dimension})"

    def distance_sql(self, column: str, parameter: str) -> str:
        """Cosine distance between ``column`` and a bound vector parameter (text form)."""
        return f"{self.cast(column)} <=> CAST({parameter} AS {self.vector_type}({self.dimension}))"


async def ensure_vector_index(
    session: AsyncSession, *, spec: VectorIndexSpec, provider: str, model: str
) -> None:
    """Register the model and create its partial HNSW index if missing (idempotent)."""
    if spec.index_type == "hnsw":
        ops = "vector_cosine_ops" if spec.vector_type == "vector" else "halfvec_cosine_ops"
        await session.execute(
            text(
                f"CREATE INDEX IF NOT EXISTS {spec.index_name} ON chunk_embeddings "
                f"USING hnsw (({spec.cast('embedding')}) {ops}) "
                f"WHERE model_key = {spec.model_key_literal}"
            )
        )
    statement = insert(EmbeddingModelRecord).values(
        model_key=spec.model_key,
        provider=provider,
        model=model,
        dimension=spec.dimension,
        index_name=spec.index_name if spec.index_type == "hnsw" else None,
        index_type=spec.index_type,
        created_at=utcnow(),
        last_used_at=utcnow(),
    )
    statement = statement.on_conflict_do_update(
        index_elements=[EmbeddingModelRecord.model_key],
        set_={"last_used_at": utcnow(), "index_type": spec.index_type},
    )
    await session.execute(statement)


async def iterative_scan_supported(session: AsyncSession) -> bool:
    """Whether pgvector has iterative index scans (0.8+: ``hnsw.iterative_scan`` and
    ``hnsw.max_scan_tuples``). Setting either on an older version fails once its library is
    loaded, so they are only set when this is true."""
    global _iterative_scans
    if _iterative_scans is None:
        # Parsing the vector literal loads pgvector's library in this backend, which defines its
        # settings; current_setting(..., true) is NULL for a setting that does not exist.
        row = (
            await session.execute(
                text(
                    "SELECT CAST('[0]' AS vector) IS NOT NULL AS loaded, "
                    "current_setting('hnsw.iterative_scan', true) AS iterative_scan"
                )
            )
        ).one()
        _iterative_scans = row.iterative_scan is not None
    return _iterative_scans


def format_vector(values: list[float]) -> str:
    """pgvector text representation."""
    return "[" + ",".join(f"{value:.7g}" for value in values) + "]"
