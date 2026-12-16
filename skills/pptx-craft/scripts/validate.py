# /// script
# requires-python = ">=3.10"
# dependencies = ["PyYAML>=6,<7", "jsonschema[format]>=4.20,<5", "pymupdf>=1.24,<2","python-pptx>=1.0"]
# ///
import json
from functools import partial

from contract import cli, index, load_files, need, require_files, validate_pair


def domain(a, d, files, done):
    if not done:
        return
    t = a["task"]
    if t in ["新規", "修正"]:
        require_files(files, "pptx", "pdf")
    if t in ["変換", "図表"]:
        require_files(files, a["target_format"])
    if t in ["新規", "修正", "図表"]:
        need(d["pages"], "PAGE_NO", "対象がない")
    if t == "修正":
        need(d["changes"], "CHANGE", "変更点がない")
    if t == "検査":
        need(not files or files <= {"md", "txt", "yaml"}, "MODE", "検査のみ")
    index(d["pages"], "page")
    for p in d["pages"]:
        if p.get("values"):
            need(len(p.get("labels", [])) == len(p["values"]), "SERIES", "図表のラベル")
    if t == "変換":
        need(a["target_format"] == "pdf", "FORMAT", "PDF変換")
    if t == "修正" and a.get("replacements"):
        need(
            set(x["page"] for x in a["replacements"]) == set(x["page"] for x in d["pages"]),
            "SCOPE",
            "置換範囲",
        )
    if a.get("pages"):
        need({x["page"] for x in d["pages"]} == set(a["pages"]), "SCOPE", "変更範囲")
    alltext = json.dumps(d["pages"], ensure_ascii=False)
    for token in a.get("locked_text", []):
        need(token in alltext, "COPY", token)


pair = partial(validate_pair, domain)
load_pair = partial(load_files, pair)
if __name__ == "__main__":
    cli(load_pair)
