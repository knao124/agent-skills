# /// script
# dependencies = ["pyyaml","jsonschema","pymupdf>=1.24,<2"]
# ///
"""ネットワークに送信せず、台帳を単一のHTMLに埋め込む。"""

import json
import sys
from argparse import ArgumentParser
from os.path import relpath
from pathlib import Path
from urllib.parse import quote

from contract import HERE, evidence_warnings, existing, local, need, pdf_source, read
from validate import load_pair


def build(inp, out, catalog, out_html: Path | None = None):
    a, b = load_pair(inp, out)
    d = b["data"]
    need(a["data"]["web"] or out_html is not None, "WEB", "閲覧版の指定なし")
    for warn in evidence_warnings(d):
        print(f"WARN {warn}", file=sys.stderr)
    if out_html is not None:
        target = Path(out_html).resolve()
    else:
        target = local(out.parent, next(f["path"] for f in b["files"] if f["format"] == "html"))
    paths = read(catalog) if catalog.exists() else {}

    def relative(path):
        return quote(relpath(existing(path), target.parent))

    for s in d["sources"]:
        loc = s.get("location", "")
        if loc.startswith(("http://", "https://")):
            s["url"] = loc
        elif s["id"] in paths or loc.lower().endswith(".pdf"):
            path, page, _ = pdf_source(s, catalog.parent, paths)
            s["url"] = relative(path) + "#page=" + str(page)
        elif loc:
            s["url"] = relative(inp.parent / loc)
    d.update(links=a["data"].get("page_links", []), access=b["access"], example=b["example"])
    for link in d["links"]:
        import pymupdf

        path = out.parent / link["document"]
        with pymupdf.open(existing(path)) as pdf:
            need(link["page"] <= len(pdf), "PAGE", link["document"])
        link["document"] = relative(path)
    template = (HERE / "assets/tree.html").read_text()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        template.replace("__CASE__", json.dumps(d, ensure_ascii=False).replace("<", r"\u003c"))
    )


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--catalog", type=Path)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    build(args.input, args.output, args.catalog or args.input.parent / "catalog.yaml", args.out)
