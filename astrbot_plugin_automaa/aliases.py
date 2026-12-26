"""Local display labels for AutoMAA's numbered slots. Never accept message markup."""

import re
from collections import Counter
from dataclasses import dataclass, field

from .automaa_status import Snapshot

NAME = r"[A-Za-z\u3400-\u9fff][A-Za-z0-9_\u3400-\u9fff-]{0,7}"
ENTRY = re.compile(rf"([1-9][0-9]{{0,5}})\.([1-9][0-9]{{0,5}})=({NAME})")
LOOKUP = re.compile(rf"(?ai)/?maa[ \t]+(?:automaa[ \t]+)?账号[ \t]+({NAME})")


@dataclass(frozen=True)
class Aliases:
    names: dict[tuple[int, int], str] = field(repr=False)
    invalid: int = 0

    @classmethod
    def parse(cls, entries: object) -> "Aliases":
        if not isinstance(entries, list):
            return cls({}, 1)
        # Ignore conflicting entries together instead of choosing an arbitrary account.
        if len(entries) > 256:
            return cls({}, len(entries))
        rows = []
        for item in entries:
            if not isinstance(item, str) or len(item) > 48:
                continue
            match = ENTRY.fullmatch(item.strip(" \t"))
            if match and not re.search(r"[0-9]{5}", match[3]):
                rows.append(((int(match[1]), int(match[2])), match[3]))
        slots = Counter(key for key, _ in rows)
        labels = Counter(name.casefold() for _, name in rows)
        names = {
            key: name for key, name in rows if slots[key] == 1 and labels[name.casefold()] == 1
        }
        return cls(names, len(entries) - len(names))

    def resolve(self, name: str) -> tuple[int, int] | None:
        return next((key for key, v in self.names.items() if v.casefold() == name.casefold()), None)

    def for_snapshot(self, status: Snapshot) -> "Aliases":
        if not self.names:
            return self
        plans = list(status.plans.values())
        counts = Counter(p.number for p in plans)
        sizes = {p.number: p.accounts for p in plans if counts[p.number] == 1}
        matched = {k: v for k, v in self.names.items() if sizes.get(k[0], 0) >= k[1]}
        return Aliases(matched, self.invalid + len(self.names) - len(matched))

    def line(self, plan: int, number: int) -> str:
        name = self.names.get((plan, number))
        return f"\n别名 · {name}" if name else ""

    def account_title(self, plan: int, number: int) -> str:
        name = self.names.get((plan, number))
        if not name:
            return ""
        text = f"账号 {number} · {name}"
        if sum(1 if ch.isascii() else 2 for ch in text) > 22:
            return f"账号 {number}\n{name}"
        return text
