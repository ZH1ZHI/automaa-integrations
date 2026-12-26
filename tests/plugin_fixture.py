"""Share one installed ZIP for the lifetime of the imported AstrBot modules."""

import atexit
import sys
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_astrbot import build  # noqa: E402


@lru_cache(maxsize=1)
def install_plugin() -> Path:
    # unittest discovers all modules up front. Per-module cleanup would remove
    # demo.json while the cached plugin is still being used by another suite.
    dest = TemporaryDirectory()
    atexit.register(dest.cleanup)
    base = Path(dest.name)
    with ZipFile(build(base / "plugin.zip")) as archive:
        archive.extractall(base)
    sys.path.insert(0, str(base))
    atexit.register(sys.path.remove, str(base))
    return base
