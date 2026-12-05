"""Build a double-clickable offline viewer from the shipped PC entry point."""

import argparse
import base64
import hashlib
from pathlib import Path
import re


SOURCE = Path(__file__).resolve().parent
IMPORT = re.compile(r"""^import\s*\{(?P<names>[\w\s,]+)\}\s*from\s*["']\./(?P<name>[\w.-]+)["'];[ \t]*$""", re.M)
EXPORT = re.compile(r"^export (?=(?:function|const) (\w+))", re.M)


def module_bundle(entry):
    """Resolve the named imports used by this viewer once, in dependency order."""
    compiled = {}
    active = set()
    chunks = []

    def visit(name):
        if name in active:
            raise ValueError(f"Circular module import: {name}")
        if name in compiled:
            return compiled[name]
        active.add(name)
        source = (SOURCE / name).read_text(encoding="utf-8")
        for match in IMPORT.finditer(source):
            dependency = visit(match["name"])
            for key in match["names"].split(","):
                if key.strip() and key.strip() not in dependency:
                    raise ValueError(f"Unsupported import {key} in {name}")
        names = set(EXPORT.findall(source))
        source = EXPORT.sub("", IMPORT.sub("", source)).strip()
        if re.search(r"^\s*(import|export)\b", source, re.M):
            raise ValueError(f"Unsupported module declaration in {name}")
        chunks.append(f"// {name}\n{source}")
        active.remove(name)
        compiled[name] = names
        return names

    visit(entry)
    return "\n\n".join(chunks)


def csp_hash(text):
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return "'sha256-" + base64.b64encode(digest).decode("ascii") + "'"


def build():
    html = (SOURCE / "index.html").read_text(encoding="utf-8")
    css = (SOURCE / "monitor.css").read_text(encoding="utf-8")
    js = module_bundle("viewer.mjs")
    if "</script" in js.lower() or "</style" in css.lower():
        raise ValueError("Embedded asset contains an HTML end tag")
    policy = (f"default-src 'none'; script-src {csp_hash(js)}; style-src {csp_hash(css)}; "
              "connect-src 'none'; base-uri 'none'; form-action 'none'")
    replacements = {
        '<meta charset="utf-8">': f'<meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="{policy}">',
        '<link rel="stylesheet" href="./monitor.css">': f"<style>{css}</style>",
        '<script type="module" src="./viewer.mjs"></script>': f'<script type="module">{js}</script>',
    }
    for old, new in replacements.items():
        if html.count(old) != 1:
            raise ValueError(f"Missing or ambiguous entry point: {old}")
        html = html.replace(old, new)
    return html.encode("utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", type=Path,
                        default=SOURCE.parent / "xlerobot-operations-offline.html")
    args = parser.parse_args()
    args.output.write_bytes(build())
