"""Build a single-file, offline command card without installing HA, AstrBot or a server."""

import ast
import json
from html import escape
from pathlib import Path

LAB = Path(__file__).resolve().parent
ROOT = LAB.parent
OUTPUT = ROOT / "dist" / "maa-command-card.html"


def keyboard():
    # Extract only literal read-only menu definitions. Do not run any plugin code.
    source = ROOT / "astrbot_plugin_automaa" / "queries.py"
    fields = {}
    for line in ast.parse(source.read_text(encoding="utf-8")).body:
        if not isinstance(line, ast.Assign) or len(line.targets) != 1:
            continue
        name = line.targets[0]
        if isinstance(name, ast.Name) and name.id in {"MENU_LABELS", "SHORTCUTS"}:
            fields[name.id] = ast.literal_eval(line.value)
    commands = fields["SHORTCUTS"]
    labels = fields["MENU_LABELS"]
    if len(labels) != 16 or list(commands) != [str(n) for n in range(1, len(labels) + 1)]:
        raise ValueError("check the numbered menu before building the card")
    return [[label, "MAA " + cmd] for label, cmd in zip(labels, commands.values(), strict=True)]


def render() -> str:
    document = (LAB / "pocket.html").read_text(encoding="utf-8")
    menu = keyboard()
    fallback = "".join(
        f"<li>{escape(label)}　<code>{escape(command)}</code></li>" for label, command in menu
    )
    data = json.dumps(menu, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    for marker, value in (
        ("/*MENU*/", data),
        ("/*LIST*/", fallback),
        ("/*MODEL*/", (LAB / "pocket.js").read_text(encoding="utf-8")),
        ("/*COPY*/", (LAB / "command_copy.js").read_text(encoding="utf-8")),
    ):
        if document.count(marker) != 1:
            raise ValueError(f"missing or duplicated placeholder {marker}")
        # Plain inline scripts work from file URLs without ES module requests.
        document = document.replace(
            marker,
            value.replace("export function ", "function ").replace("export const ", "const "),
        )
    return document


if __name__ == "__main__":
    result = render()
    OUTPUT.parent.mkdir(exist_ok=True)
    OUTPUT.write_text(result, encoding="utf-8", newline="\n")
    print(OUTPUT.name, len(result.encode("utf-8")), "bytes")
