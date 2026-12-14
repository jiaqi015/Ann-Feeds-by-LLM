"""Build the F1 entry page from local assets. Native modules stay directly editable."""

from __future__ import annotations

import json
import re
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def version(path: str) -> str:
    digest = sha256((ROOT / path).read_bytes()).hexdigest()[:10]
    return f"{path}?v={digest}"


def render() -> str:
    page = (ROOT / "index.template.html").read_text(encoding="utf-8")
    modules = ["app.js", *(f"src/{p.name}" for p in sorted((ROOT / "src").glob("*.js")))]
    imports = {f"./{name}": f"./{version(name)}" for name in modules}
    tags = [f'<script type="importmap">{json.dumps({"imports": imports})}</script>']
    tags.extend(f'<link rel="modulepreload" href="{path}">' for path in imports.values())
    if page.count("<!-- modules -->") != 1:
        raise ValueError("Missing module entry in index.template.html")
    page = page.replace("<!-- modules -->", "\n".join(tags))
    return re.sub(r'"(app\.css|assets/[\w./-]+)"', lambda m: f'"{version(m[1])}"', page)


if __name__ == "__main__":
    (ROOT / "index.html").write_text(render(), encoding="utf-8")
