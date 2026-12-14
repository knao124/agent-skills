"""Cross-check the research register, rendered slides, page map and source ledger."""

import argparse
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

import fitz
from pptx import Presentation


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def flat(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def verify(source, stem):
    register = read(source)
    pages = read(stem.with_suffix(".json"))
    slides = Presentation(stem.with_suffix(".pptx")).slides
    pdf = fitz.open(stem.with_suffix(".pdf"))
    if len(pages) != len(slides) or len(pdf) != len(pages):
        raise ValueError("PPTX、PDF、ページ対応表の枚数が不一致")
    errors = []
    expected = {}
    seen = Counter()
    anchors = {}
    links = set()
    for section in register["sections"]:
        for branch in section["branches"]:
            n = len(branch["items"])
            for i, item in enumerate(branch["items"], 1):
                if item["id"] in expected:
                    raise ValueError("重複ID " + item["id"])
                expected[item["id"]] = (branch["code"], item, f"({i}/{n})")
    for index, page in enumerate(pages):
        num = index + 1
        if page["page"] != num:
            errors.append(f"p.{num} ページ番号不一致")
        doc = pdf[index]
        screen = flat(doc.get_text())
        native = flat("".join(s.text for s in slides[index].shapes if s.has_text_frame))
        branch = page["branch"]
        if not page["ids"]:
            anchors[branch] = anchors.get(branch, "") + screen
            links.update(
                (branch, x["page"] + 1)
                for x in doc.get_links()
                if x["kind"] == fitz.LINK_GOTO
            )
            continue
        for key in page["ids"]:
            seen[key] += 1
            code, item, position = expected[key]
            if code != branch or (code, num) not in links:
                errors.append(f"p.{num} {key} 案内からの遷移先が不一致")
            if flat(item["label"]) not in anchors.get(code, ""):
                errors.append(f"p.{num} {key} 目次の項目名が不一致")
            required = [
                item["label"],
                position,
                "事実" if item["status"] == "事実" else "未検証",
            ]
            if item["status"] == "疑問":
                required += ["確認の目的", item["purpose"]]
            for field in required:
                if not field or flat(field) not in native or flat(field) not in screen:
                    errors.append(f"p.{num} {key} 表示不一致 {field}")
    if seen != Counter(expected.keys()):
        errors.append("項目の重複または欠落")
    if not pdf.get_toc():
        errors.append("PDFにしおりなし")
    if errors:
        raise ValueError(f"{len(errors)} errors\n" + "\n".join(errors[:12]))
    print(f"照合済み　{len(pages)}頁、{len(anchors)}分類、本文{len(seen)}件")
    pdf.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("register", type=Path)
    parser.add_argument("stem", type=Path)
    args = parser.parse_args()
    verify(args.register, args.stem)
