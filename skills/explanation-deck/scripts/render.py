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
    for page in pages:
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        lib.standard(
            slide,
            page,
            a["data"].get("evidence") or b["data"].get("evidence", {}),
            assets,
            b,
            a["data"]["audience"] + "　／　" + page["role"],
        )
    lib.save(prs, files, pages, bookmarks=[[1, p["title"], p["page"]] for p in pages])


if __name__ == "__main__":
    main()
