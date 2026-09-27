"""Pseudo-source for documents uploaded by administrators."""

from backend.sources.base import SourceDefinition

UPLOAD_DEFINITIONS = {
    domain: SourceDefinition(
        key=f"upload_{domain}",
        name=f"Uploaded documents ({label})",
        issuer="Uploaded by administrator",
        domain=domain,
        source_type="upload",
        authority_score=0.6,
        base_url="",
        description=(
            "Documents uploaded manually. Their authority is lower than crawled official "
            "sources unless the uploader marks them as an official copy."
        ),
        allowed_hosts=frozenset(),
        crawler_class=None,
    )
    for domain, label in (("finance", "Finance"), ("tax", "Tax"))
}

# Authority for uploads the administrator marks as a copy of an official publication.
OFFICIAL_UPLOAD_AUTHORITY = 0.85
