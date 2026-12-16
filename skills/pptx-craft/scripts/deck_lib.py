"""用途共通の編集可能な図表、原資料抜粋、変換処理。"""

import argparse
import re
from pathlib import Path
from tempfile import TemporaryDirectory

import _fact_deck_pl as charts
import _fact_deck_primitives as prim
import pymupdf as pdf
from _fact_deck_evidence import _draw_excerpt_image_frame
from contract import digest, fingerprint, index, local, need, pdf_source, read
from pptx import Presentation
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches


def arguments():
    from validate import load_pair

    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--assets", type=Path)
    args = parser.parse_args()
    assets = args.assets or args.input.parent
    a, b = load_pair(args.input, args.output, assets=assets)
    need(b.get("data") and a["data"].get("stage") != "構成案", "STATE", "描画可能な原稿が必要です")
    files = {f["format"]: local(args.output.parent, f["path"]) for f in b["files"]}
    for f in files.values():
        need(f not in (args.input.resolve(), args.output.resolve()), "PATH", str(f))
        f.parent.mkdir(parents=True, exist_ok=True)
    return a, b, assets, files


def presentation():
    prs = Presentation()
    prs.slide_width = Inches(prim.SLIDE_W)
    prs.slide_height = Inches(prim.SLIDE_H)
    return prs


def box(slide, x, y, w, h, text, pt=12, bold=False, color=prim.NAVY, *, center=False, right=False):
    size = prim.fit_pt(text, w, pt, bold, min_pt=8)
    need(
        prim.measure_text_in(text, size, bold) <= w + 0.04,
        "WIDTH",
        "表示幅を超えます。構成案で分割してください " + text,
    )
    align = PP_ALIGN.CENTER if center else PP_ALIGN.RIGHT if right else PP_ALIGN.LEFT
    return prim.add_textbox(
        slide, x, y, w, h, [{"runs": [(text, size, bold, color)], "align": align}], word_wrap=False
    )


def notice(doc):
    return ("架空の記入例　" if doc["example"] else "") + doc["access"]


def footer(slide, page, b, source):
    box(
        slide,
        0.55,
        6.48,
        9.4 if "branch_id" in page else 12.2,
        0.32,
        "　".join(page["caveats"]),
        10,
        False,
        prim.SLATE_DARK,
    )
    prim.add_hline(slide, 0.55, 6.89, 12.22)
    box(
        slide,
        0.55,
        6.97,
        9.55,
        0.28,
        ("出典　" + source) if source else "",
        9,
        False,
        prim.TEXT_MUTED,
    )
    box(slide, 10.24, 6.97, 2.53, 0.28, notice(b) + "　" + str(page["page"]), 9, True, right=True)


def excerpt(slide, x, y, w, h, source, text, assets):
    catalog = read(assets / "catalog.yaml") if (assets / "catalog.yaml").is_file() else {}
    path, num, row = pdf_source(source, assets, catalog)
    with pdf.open(path) as doc, TemporaryDirectory() as tmp:
        page = doc[num - 1]
        hits = page.search_for(text)
        need(hits, "EXCERPT", "原文が指定ページにありません")
        area = pdf.Rect(row.get("crop", list(page.rect)))
        need(page.rect.contains(area) and not area.is_empty, "CROP", "切り出し範囲")
        selected = [hit for hit in hits if area.contains(hit)]
        need(
            selected and re.sub(r"\s+", "", text) in re.sub(r"\s+", "", page.get_text(clip=area)),
            "CROP",
            "原文を含めてください",
        )
        if "crop" not in row:
            area = pdf.Rect(selected[0])
            for hit in selected:
                area |= hit
            area = (area + (-18, -25, 18, 25)) & page.rect
        scale = row.get("scale", 3)
        need(1 <= scale <= 6, "CROP", "解像度")
        for rect in selected:
            page.draw_rect(rect + (-1, -1, 1, 1), color=(0.95, 0.5, 0.04), width=1)
        pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), clip=area)
        image = Path(tmp) / "excerpt.png"
        pix.save(image)
        _draw_excerpt_image_frame(
            slide,
            x,
            y,
            w,
            h,
            image,
            pix.width,
            pix.height,
            dict(
                status="事実",
                source=source["title"] + "　" + source["revision"],
                locator=source["locator"],
            ),
            include_source_in_hdr=True,
        )


def detail(slide, page, evidence, assets, top=1.62):
    facts = index(evidence.get("facts", []))
    sources = index(evidence.get("sources", []))
    v = page["visual"]
    rows = [facts[k] for k in v.get("series", [])]
    values = page.get("values") or [f["number"] for f in rows]
    unit = page.get("unit") or (rows[0]["unit"] if rows else "")
    labels = page.get("labels") or [f["period"] for f in rows]
    if len(set(labels)) < len(labels):
        labels = [f["subject"] + "　" + f["metric"] for f in rows]
    sid = v.get("source_id")
    width = 5.95 if sid and values else prim.CONTENT_W
    if page.get("speaker_note"):
        slide.notes_slide.notes_text_frame.text = page["speaker_note"]
    if v["type"] in ("商流", "時系列"):
        from _fact_deck_evidence import render_flow_body, render_timeline_body

        draw = render_flow_body if v["type"] == "商流" else render_timeline_body
        item = dict(
            id=str(page["page"]),
            status=page.get("badge", "事実"),
            text=page["message"],
            label=page["title"],
            visual=v,
        )
        draw(slide, item, top)
        if page["bullets"]:
            box(slide, 0.55, top - 0.42, 12.2, 0.34, "　".join(page["bullets"]), 12)
        return
    if values:
        need(v["type"] != "構成比" or not sid, "LAYOUT", "構成比と原文は別ページで提示してください")
        need(len(values) == len(labels), "SERIES", "図表のラベルと数値が対応していません")
        if v["type"] == "表":
            need(len(values) * 0.4 <= 4.65, "LAYOUT", "表を複数ページに分けてください")
            for n, (label, value) in enumerate(zip(labels, values)):
                y = top + n * 4.65 / len(values)
                box(slide, 0.55, y, width * 0.65, 0.36, label, 13)
                box(
                    slide,
                    0.55 + width * 0.65,
                    y,
                    width * 0.35,
                    0.36,
                    f"{value:,}{unit}",
                    14,
                    True,
                    right=True,
                )
                prim.add_hline(slide, 0.55, y + 0.38, width)
        elif v["type"] == "構成比":
            from decimal import Decimal

            charts.render_composition(
                slide,
                dict(
                    labels=labels,
                    values=values,
                    total=sum(Decimal(str(x)) for x in values),
                    unit=unit,
                ),
                top,
                4.8,
                v.get("title") or page["title"],
            )
        else:
            draw = charts.render_line_chart if v["type"] == "折れ線" else charts.render_bar_chart
            draw(
                slide,
                0.55,
                top,
                width,
                6.32 - top,
                v.get("title") or page.get("chart_title") or (rows[0]["metric"] if rows else "比較対象と実績"),
                labels,
                values,
                unit,
            )
    if sid:
        left = 6.85 if values else 0.55
        excerpt(slide, left, top, 12.78 - left, 6.25 - top, sources[sid], v["excerpt"], assets)
    if not values and not sid:
        lines = page["bullets"] or [
            facts[k]["metric"] + "　" + facts[k]["value"] for k in page.get("fact_ids", [])
        ]
        need(len(lines) * 0.68 <= 4.25, "LAYOUT", "本文を複数ページに分けてください")
        for j, line in enumerate(lines):
            y = top + 0.2 + j * 4.25 / len(lines)
            prim.add_hline(slide, 0.55, y, 12.23)
            box(slide, 0.55, y + 0.13, 12.2, 0.54, line, 17, True if j == 0 else False)
    elif page["bullets"]:
        box(slide, 0.55, top - 0.42, 12.2, 0.34, "　".join(page["bullets"]), 12)


def cover(slide, page, b, meta_line=""):
    """Clean executive cover / orientation slide (role='表紙') with zero AI-slop ornaments."""
    bg = slide.background
    bg.fill.solid()
    bg.fill.fore_color.rgb = prim.rgb(prim.WHITE)
    prim.add_hline(slide, 0.55, 0.52, 12.22, color_hex=prim.BLUE, thickness_pt=2.0)
    kicker = "　".join(x for x in (notice(b), meta_line) if x)
    if kicker:
        box(slide, 0.55, 0.64, 12.20, 0.30, kicker, 10, True, prim.TEXT_MUTED)
    title_txt = page["title"]
    t_pt = prim.fit_pt(title_txt, 12.20, 26, True, min_pt=16)
    prim.add_textbox(
        slide,
        0.55,
        1.10,
        12.20,
        0.90,
        [{"runs": [(title_txt, t_pt, True, prim.NAVY)], "align": PP_ALIGN.LEFT}],
        word_wrap=True,
    )
    cur_y = 2.08
    if page.get("subtitle"):
        box(slide, 0.55, cur_y, 12.20, 0.36, page["subtitle"], 13, False, prim.SLATE_DARK)
        cur_y += 0.44
    prim.add_hline(slide, 0.55, cur_y, 12.22, color_hex=prim.BORDER, thickness_pt=0.9)
    cur_y += 0.22
    msg = page["message"]
    m_pt = prim.fit_pt(msg, 12.20, 15, True, min_pt=11)
    prim.add_textbox(
        slide,
        0.55,
        cur_y,
        12.20,
        0.68,
        [{"runs": [(msg, m_pt, True, prim.BLUE)], "align": PP_ALIGN.LEFT}],
        word_wrap=True,
    )
    cur_y += 0.80
    bullets = page.get("bullets", [])
    if bullets:
        avail_h = max(1.2, 6.20 - cur_y)
        step = min(0.56, avail_h / max(len(bullets), 1))
        for j, line in enumerate(bullets):
            y = cur_y + j * step
            b_pt = prim.fit_pt("・" + line, 12.00, 12, False, min_pt=9.5)
            prim.add_textbox(
                slide,
                0.65,
                y,
                12.00,
                step,
                [{"runs": [("・" + line, b_pt, False, prim.TEXT_MAIN)], "align": PP_ALIGN.LEFT}],
                word_wrap=True,
            )
    footer(slide, page, b, page.get("as_of") or "")


def standard(slide, page, evidence, assets, b, heading):
    box(slide, 0.55, 0.15, 12.2, 0.3, heading, 11, True, prim.BLUE)
    box(slide, 0.55, 0.47, 12.2, 0.57, page["title"], 23, True).name = "page-title"
    top = 1.58
    if page["message"] != page["title"]:
        box(slide, 0.55, 1.07, 12.2, 0.42, page["message"], 15, True)
        top += 0.47
    detail(slide, page, evidence, assets, top)
    footer(slide, page, b, page.get("source") or "　".join(page.get("citations", [])))


def save(prs, files, pages, links=None, bookmarks=None):
    prs.save(files["pptx"])
    # Serialization normalizes namespace declarations on links and table cells.
    saved = Presentation(files["pptx"])
    saved.core_properties.comments = "deck-v1:" + digest(pages) + ":" + fingerprint(saved)
    saved.save(files["pptx"])
    prim.patch_theme_fonts(files["pptx"])
    if "pdf" in files:
        prim.convert_to_pdf(files["pptx"], files["pdf"])
        if links or bookmarks:
            prim.postprocess_pdf(files["pdf"], links or {}, {}, bookmarks or [])
