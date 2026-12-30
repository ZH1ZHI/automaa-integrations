"""Build local and release installers with the same reproducible ZIP format."""

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def pack(path: Path, entries: dict[str, bytes]) -> Path:
    # Keep the last good installer until the new file passes validation.
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as temp:
        archive = Path(temp) / path.name
        with ZipFile(archive, "w") as z:
            for name, data in sorted(entries.items()):
                info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                z.writestr(info, data, compress_type=ZIP_DEFLATED)
        with ZipFile(archive) as z:
            if z.namelist() != sorted(entries) or z.testzip() is not None:
                raise OSError("压缩包验证失败。")
        return archive.replace(path)
