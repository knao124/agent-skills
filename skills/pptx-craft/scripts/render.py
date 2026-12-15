# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml", "jsonschema", "python-pptx>=1.0", "pymupdf>=1.24,<2", "pillow", "fonttools"]
# ///
"""新規作成・既存資料の指定箇所の置換・PDF変換・検査。"""

from tempfile import TemporaryDirectory

import _fact_deck_primitives as prim
import deck_lib as lib
import pymupdf
from contract import need
from pptx import Presentation


def main():
    a, b, assets, files = lib.arguments()
    spec = a["data"]
    task = spec["task"]
    pages = b["data"]["pages"]
    if task in ("修正", "変換", "検査"):
        originals = [
            m["location"]
            for m in spec["materials"]
            if m.get("location", "").lower().endswith(".pptx")
        ]
        need(len(originals) == 1, "SOURCE", "修正・変換・検査対象のPPTXを1本指定してください")
        source = assets / originals[0]
        need(source.resolve() not in files.values(), "PATH", "原本を保存してください")
        if task == "検査":
            from pptx_lint import lint_pptx

            issues = lint_pptx(str(source))
            report = "\n".join(str(i) for i in issues) or "機械検査で指摘なし"
            print(report)
            for file in files.values():
                if file.suffix == ".yaml":
                    import yaml

                    file.write_text(yaml.safe_dump([vars(i) for i in issues], allow_unicode=True))
                else:
                    file.write_text(report + "\n")
            need(not any(i.severity == "FAIL" for i in issues), "LINT", "要修正")
            return
        if task == "変換":
            need(spec["target_format"] == "pdf", "FORMAT", "PPTXからPDFへの変換を指定してください")
            prim.convert_to_pdf(source, files["pdf"])
            return
        prs = Presentation(source)
        changes = spec.get("replacements", [])
        need(
            {c["page"] for c in changes} == {p["page"] for p in pages},
            "SCOPE",
            "変更ページが一致しません",
        )
        for c in changes:
            slide = prs.slides[c["page"] - 1]
            runs = [
                r
                for sh in slide.shapes
                if sh.has_text_frame and ("shape_id" not in c or sh.shape_id == c["shape_id"])
                for p in sh.text_frame.paragraphs
                for r in p.runs
                if r.text == c["before"]
            ]
            need(len(runs) == 1, "EDIT", "置換対象の書式付き文字列を一意に特定できません")
            runs[0].text = c["after"]
        for token in spec.get("locked_text", []):
            need(
                any(token in sh.text for s in prs.slides for sh in s.shapes if sh.has_text_frame),
                "COPY",
                token,
            )
    else:
        prs = lib.presentation()
        for page in pages:
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            lib.standard(slide, page, {}, assets, b, lib.notice(b))
    with TemporaryDirectory() as work:
        from pathlib import Path

        files.setdefault("pptx", Path(work) / "deck.pptx")
        if {"svg", "png"} & files.keys():
            files.setdefault("pdf", Path(work) / "deck.pdf")
        lib.save(prs, files, pages)
        if {"svg", "png"} & files.keys():
            need(len(pages) == 1, "SCOPE", "画像出力は1枚ずつ指定してください")
            with pymupdf.open(files["pdf"]) as pdf:
                if "svg" in files:
                    files["svg"].write_text(pdf[0].get_svg_image())
                if "png" in files:
                    pdf[0].get_pixmap(matrix=pymupdf.Matrix(2, 2)).save(files["png"])


if __name__ == "__main__":
    main()
