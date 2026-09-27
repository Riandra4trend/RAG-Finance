"""Full-text search configuration shared by the ORM, the migration and the queries."""

import re

_REGCONFIG_PATTERN = re.compile(r"^[a-z_]+$")


def validate_regconfig(config: str) -> str:
    """Return a safe Postgres text-search configuration name.

    The value is interpolated into DDL/SQL, so only plain identifiers are accepted.
    """
    normalized = config.strip().lower()
    if not _REGCONFIG_PATTERN.match(normalized):
        raise ValueError(f"Invalid FTS_CONFIG value: {config!r}")
    return normalized


def search_vector_sql(config: str) -> str:
    """Generated-column expression: the hierarchy heading outranks body text."""
    cfg = validate_regconfig(config)
    return (
        f"setweight(to_tsvector('{cfg}'::regconfig, coalesce(heading, '')), 'A') || "
        f"setweight(to_tsvector('{cfg}'::regconfig, coalesce(text, '')), 'B')"
    )
