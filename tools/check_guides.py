"""Check this project's inline Markdown links and simple GitHub heading anchors offline."""

from __future__ import annotations

import posixpath
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

GUIDES = ("README.md", "docs/**/*.md", "astrbot_plugin_automaa/README.md", "lab/resident/README.md")


def prose(text: str):
    fence = ""
    for number, line in enumerate(text.splitlines(), 1):
        if fence:
            if line.strip().startswith(fence):
                fence = ""
        elif match := re.match(r"^\s*(`{3,}|~{3,})", line):
            fence = match[1]
        else:
            yield number, line


def anchors(text: str) -> set[str]:
    ids = set()
    for _, line in prose(text):
        ids.update(re.findall(r'<a (?:name|id)="([^"]+)"', line))
        if match := re.match(r"^#{1,6}\s+(.+)", line):
            base = re.sub(r"[^\w -]", "", match[1].strip().lower()).replace(" ", "-")
            slug = base
            count = 0
            while slug in ids:
                count += 1
                slug = f"{base}-{count}"
            ids.add(slug)
    return ids


def links(text: str):
    for number, line in prose(text):
        line = re.sub(r"`[^`]*`", "", line)
        for target in re.findall(r"\]\(([^) ]+)\)", line):
            yield number, target


def exists(root: Path, target: Path) -> bool:
    # APFS may accept a case typo that breaks the link on GitHub and Linux.
    if target.is_absolute() or ".." in target.parts:
        return False
    current = root
    for part in target.parts:
        if not current.is_dir() or part not in {p.name for p in current.iterdir()}:
            return False
        current /= part
        if current.is_symlink():
            return False
    return True


def check(root: Path) -> list[str]:
    guides = {
        p.relative_to(root): p.read_text(encoding="utf-8")
        for pattern in GUIDES
        for p in root.glob(pattern)
    }
    headings = {p: anchors(text) for p, text in guides.items()}
    broken = []
    for source, text in guides.items():
        for line, url in links(text):
            parts = urlsplit(url)
            if parts.scheme or parts.netloc:
                continue
            target = source
            if parts.path:
                target = Path(posixpath.normpath(source.parent / unquote(parts.path)))
            if not exists(root, target) or (
                parts.fragment and unquote(parts.fragment) not in headings.get(target, set())
            ):
                broken.append(f"{source}:{line}: {url}")
    return sorted(broken)


if __name__ == "__main__":
    errors = check(Path(__file__).resolve().parents[1])
    if errors:
        raise SystemExit("\n".join(errors))
    print("Local guide links and anchors verified.")
