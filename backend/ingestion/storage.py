"""Content-addressed storage for original documents.

Files are stored as ``<storage_dir>/<sha[:2]>/<sha>.<ext>``: identical downloads are
stored once, paths never collide, and a file can always be re-verified against the
``file_hash`` recorded on its document version.
"""

import os
import tempfile
from pathlib import Path

from backend.ingestion.text import sha256_bytes

_EXTENSIONS = {"pdf": "pdf", "docx": "docx", "html": "html", "txt": "txt"}


class FileStorage:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()

    def save(self, data: bytes, kind: str) -> tuple[str, str]:
        """Store ``data`` and return ``(sha256, relative_path)``."""
        digest = sha256_bytes(data)
        relative = f"{digest[:2]}/{digest}.{_EXTENSIONS.get(kind, 'bin')}"
        target = self.root / relative
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            # Write atomically so a crash never leaves a truncated file behind.
            fd, temp_path = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                os.replace(temp_path, target)
            except BaseException:
                Path(temp_path).unlink(missing_ok=True)
                raise
        return digest, relative

    def resolve(self, relative_path: str) -> Path:
        path = (self.root / relative_path).resolve()
        if self.root not in path.parents:
            raise ValueError("Path escapes the storage directory.")
        return path

    def read(self, relative_path: str) -> bytes:
        return self.resolve(relative_path).read_bytes()

    def exists(self, relative_path: str) -> bool:
        try:
            return self.resolve(relative_path).exists()
        except ValueError:
            return False

    def usage_bytes(self) -> int:
        if not self.root.exists():
            return 0
        return sum(path.stat().st_size for path in self.root.rglob("*") if path.is_file())
