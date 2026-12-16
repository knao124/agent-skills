# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml", "jsonschema", "python-pptx>=1.0", "pymupdf>=1.24,<2", "pillow", "fonttools"]
# ///
"""採用した説明順で見出し、本文、図、留保を組む。"""

import deck_lib as lib


def main():
    a, b, assets, files = lib.arguments()
    prs = lib.presentation()
    pages = b["data"]["pages"]
    ev = a["data"].get("evidence") or b["data"].get("evidence", {})
    for page in pages:
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        if page["role"] == "表紙":
            meta_line = "　".join(
                x
                for x in (
                    a["data"].get("audience", ""),
                    f"基準日：{ev.get('as_of', '')}" if ev.get("as_of") else "",
                )
                if x
            )
            lib.cover(slide, page, b, meta_line=meta_line)
            continue
        lib.standard(
            slide,
            page,
            ev,
            assets,
            b,
            a["data"]["audience"] + "　／　" + page["role"],
        )
    lib.save(prs, files, pages, bookmarks=[[1, p["title"], p["page"]] for p in pages])


if __name__ == "__main__":
    main()
