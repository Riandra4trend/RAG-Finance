import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Final

logger = logging.getLogger(__name__)

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
PACKAGE_FILE: Final = REPO_ROOT / "package.json"
VERSION_KEY: Final = "version"
DEV_VERSION: Final = "dev"


@lru_cache(maxsize=8)
def package_version(path: Path = PACKAGE_FILE) -> str | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("package_version_unreadable", extra={"path": str(path), "error": f"{type(exc).__name__}: {exc}"})
        return None
    version = data.get(VERSION_KEY) if isinstance(data, dict) else None
    return version.strip() if isinstance(version, str) and version.strip() else None


def resolve_app_version(configured: str | None, path: Path = PACKAGE_FILE) -> str:
    return package_version(path) or (configured or "").strip() or DEV_VERSION
