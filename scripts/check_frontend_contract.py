#!/usr/bin/env python3
"""Static contract checks for HTML, JavaScript event bindings, and API routes."""
from html.parser import HTMLParser
from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[1]
HTML_PATH = ROOT / "static" / "index.html"
JS_PATH = ROOT / "static" / "app.js"
PY_PATH = ROOT / "main.py"


class IdParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key == "id" and value:
                self.ids.add(value)


html = HTML_PATH.read_text(encoding="utf-8")
js = JS_PATH.read_text(encoding="utf-8")
backend = PY_PATH.read_text(encoding="utf-8")

parser = IdParser()
parser.feed(html)

# This element is inserted dynamically by selectGame() when roulette is selected.
dynamic_ids = {"rouletteNumberChoice"}
errors = []

for element_id in re.findall(r'\$\(["\']([^"\']+)["\']\)\.addEventListener\s*\(', js):
    if element_id not in parser.ids and element_id not in dynamic_ids:
        errors.append(f"JavaScript registers an event handler for missing HTML id: {element_id}")

api_calls = set(re.findall(r'\bapi\(["\'](/api/[^"\']+)["\']', js))
api_routes = set(re.findall(r'@app\.(?:get|post|put|delete|patch)\(["\'](/api/[^"\']+)["\']', backend))
for path in sorted(api_calls - api_routes):
    errors.append(f"JavaScript calls an API route that does not exist: {path}")

if errors:
    print("\n".join(errors), file=sys.stderr)
    raise SystemExit(1)

print(
    f"Frontend contract OK: {len(parser.ids)} HTML IDs, "
    f"{len(api_calls)} API calls, {len(api_routes)} backend API routes."
)
