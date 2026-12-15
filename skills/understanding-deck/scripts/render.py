# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml", "jsonschema", "python-pptx>=1.0", "pymupdf>=1.24,<2", "pillow", "fonttools"]
# ///
"""ページ別の本文、相互リンク、図表と対応テキストを同じ原稿から生成する。"""

from collections import defaultdict

import _fact_deck_primitives as prim
import pymupdf as pdf
from check_fact_pages import check_navigation, flat
from contract import index, need
from deck_lib import arguments, box, detail, footer, notice, presentation, save
from financial import render as financial
from paginate import sections
from pptx.oxml.ns import qn
from render_fact_deck import build_navigation_slide


def verify(prs, path, pages, targets, returns, breadcrumbs, bookmarks):
    numbers = {s.part: i for i, s in enumerate(prs.slides, 1)}
    with pdf.open(path) as doc:
        need(doc.get_toc() == bookmarks and len(doc) == len(pages), "PDF", "しおり・ページ数")
        for p, slide, printed in zip(pages, prs.slides, doc):
            n = p["page"]
            if n in targets:
                failures = []
                check_navigation(slide, printed, targets[n], numbers, failures.append)
                need(not failures, "NAV", str((n, failures)))
            else:
                back = [
                    numbers[slide.part.related_part(t.get(qn("r:id")))]
                    for t in slide._element.xpath(".//a:hlinkClick")
                    if t.get("action") == "ppaction://hlinksldjump"
                ]
                need(
                    back
                    == [returns[n]]
                    == [l["page"] + 1 for l in printed.get_links() if l["kind"] == pdf.LINK_GOTO],
                    "BACK",
                    n,
                )
                for rect, expected in [
                    ((0, 0, 800, 34), breadcrumbs[n]),
                    ((801, 0, 960, 34), p["badge"]),
                ]:
                    need(
                        flat(expected) in flat(printed.get_text(clip=rect)),
                        "POSITION",
                        str((n, expected, printed.get_text(clip=rect))),
                    )


def main():
    a, b, assets, files = arguments()
    d = b["data"]
    pages = d["pages"]
    e = a["data"].get("evidence") or d["evidence"]
    sources = index(e["sources"])
    facts = index(e["facts"])
    branches = index(e["branches"])
    trees, groups = sections(e, pages)
    navs = [p for p in pages if p["role"] == "目次"]
    targets = {}
    returns = {}
    links = {}
    crumbs = {}
    toc = []
    by_branch = defaultdict(list)
    for p in navs:
        n = p["page"]
        by_branch[p["branch_id"]].append(n)
        targets[n] = {}
        for link in p["links"]:
            dest = link["page"]
            target = pages[dest - 1]
            own = target["branch_id"] == p["branch_id"]
            label = ("" if own else "参照　") + link["label"]
            targets[n][dest] = dict(
                status=target["role"], label=label, display_label=label, cross_reference=not own
            )
            if own:
                returns[dest] = n
    prs = presentation()
    slides = [prs.slides.add_slide(prs.slide_layouts[6]) for _ in pages]
    md = ["# " + e["scope"], notice(b), *e["highlights"]]
    for slide, p in zip(slides, pages):
        key = p["branch_id"]
        br = branches[key]
        n = p["page"]
        md += ["", f"## p.{n}　{p['title']}", "", p["message"], *p["bullets"], *p["caveats"]]
        if p["role"] == "目次":
            chunk = by_branch[key]
            sec = next(s for s in trees if s["title"] == br["tree"])
            meta = dict(title=e["scope"], notice=notice(b))
            links[n] = build_navigation_slide(
                slide,
                meta,
                trees,
                sec,
                groups[key],
                [(v, k) for k, v in targets[n].items()],
                chunk.index(n) + 1,
                len(chunk),
                navs.index(p) + 1,
                len(navs),
                n,
                len(pages),
                len(groups),
                slides,
            )
            # Use the approved summary in the caption below the tree.
            caption = next(
                (
                    sh
                    for sh in slide.shapes
                    if sh.has_text_frame
                    and sh.text.startswith(("この分類の収録内容", "「参照」は"))
                ),
                None,
            )
            if caption:
                caption.text_frame.paragraphs[0].runs[0].text = p["message"]
            toc.append([1, br["tree"] + " › " + p["title"], n])
            md.extend(f"- {v['label']}　p.{k}" for k, v in targets[n].items())
            continue
        crumbs[n] = f"{br['tree']} › {br['label']}（{p['position']}）› {p['title']}"
        toc.append([2, crumbs[n] + "　" + p["badge"], n])
        md.extend([crumbs[n], p["badge"]])
        box(slide, 0.55, 0.11, 10.35, 0.32, crumbs[n], 11, True)
        color = prim.BLUE if p["badge"] == "事実" else prim.AMBER
        prim.add_rect(slide, 11.66, 0.12, 1.12, 0.32, fill_hex=color)
        box(slide, 11.66, 0.12, 1.12, 0.32, p["badge"], 11, True, prim.WHITE, center=True)
        box(slide, 0.55, 0.52, 12.2, 0.53, p["message"], 20, True)
        prim.add_hline(slide, 0.55, 1.07, 12.22)
        v = p["visual"]
        if v["type"] in ("通期PL", "上期費用構成", "部門利益増減"):
            box(slide, 0.55, 1.12, 12.2, 0.31, "　".join(p["bullets"]), 11)
            md.extend(financial(slide, v, [facts[k] for k in v["series"]]))
        else:
            detail(slide, p, e, assets, 1.65)
        ids = []
        for k in p["fact_ids"]:
            f = facts[k]
            ids.extend(f["source_ids"])
            md.append(
                f"- {k}　{f['subject']}　{f['period']}　{f['metric']}　{f['value']}　"
                + "、".join(f["source_ids"])
            )
            if f.get("calculation"):
                md.append(f["calculation"]["formula"])
            if f.get("supersedes"):
                md.append("訂正前　" + facts[f["supersedes"]]["value"])
        if v.get("source_id"):
            ids.append(v["source_id"])
            md.append(v["excerpt"])
        refs = []
        for k in dict.fromkeys(ids):
            s = sources[k]
            ref = "　".join(s[x] for x in ("title", "revision", "locator"))
            refs.append(ref)
            md.append("- " + k + "　" + ref)
        footer(slide, p, b, " ／ ".join(dict.fromkeys(refs)))
        dest = returns[n]
        rect = (10.13, 6.47, 2.65, 0.32)
        back = box(slide, *rect, f"目次に戻る　p.{dest}", 10, True, prim.BLUE, right=True)
        prim.attach_slide_jump(back, slide, slides[dest - 1])
        links[n] = [dict(target_page=dest, rect_in=rect)]
    save(prs, files, pages, links, toc)
    from pptx import Presentation

    verify(Presentation(files["pptx"]), files["pdf"], pages, targets, returns, crumbs, toc)
    files["md"].write_text("\n".join(md) + "\n")


if __name__ == "__main__":
    main()
