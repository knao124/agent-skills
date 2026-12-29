"""Verify both rendered formats against the register, not just against each other."""

import argparse
import json
import re
import unicodedata
from pathlib import Path
from urllib.parse import unquote

import fitz
from pptx import Presentation
from pptx.oxml.ns import qn


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def flat(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))


def plan(register):
    """Derive the expected physical order independently of the generated map."""
    pages, toc = [], []
    seen = set()
    by_key = {}
    cursor = 1
    for sec in register["sections"]:
        for br in sec["branches"]:
            n_own = len(br["items"])
            n_rel = len(br.get("related", []))
            if n_own > 0:
                n_own_chunks = (n_own + 13) // 14
                n_own_last = n_own - (n_own_chunks - 1) * 14
                ref_cap = 6 if 1 <= n_own_last <= 4 else 4
                extra_refs = max(0, n_rel - ref_cap)
                n_chunks = n_own_chunks + (extra_refs + 13) // 14
            else:
                n_chunks = max(1, (n_rel + 13) // 14)
            cursor += n_chunks
            for it in br["items"]:
                by_key[it["id"]] = (cursor, br["code"], it)
                cursor += 1
    for sec in register["sections"]:
        toc.append([1, flat(sec["code"] + sec["title"]), len(pages) + 1])
        for br in sec["branches"]:
            code, items = br["code"], br["items"]
            if not items:
                raise ValueError(f"{code} 空の分類。未調査の項目を疑問として残す")
            toc.append([2, flat(code + br["title"] + br["coverage"]), len(pages) + 1])
            own_entries = [(by_key[it["id"]][0], it) for it in items]
            rel_entries = []
            for key in br.get("related", []):
                if key not in by_key or by_key[key][1] == code:
                    raise ValueError("関連参照先が不正")
                page, owner, it = by_key[key]
                rel_entries.append((page, {**it, "cross_reference": True, "label": f"参照 {owner}　{it['label']}"}))
            chunks = [own_entries[i : i + 14] for i in range(0, len(own_entries), 14)]
            if rel_entries:
                ref_cap = 6 if 1 <= len(chunks[-1]) <= 4 else 4
                chunks[-1] = chunks[-1] + rel_entries[:ref_cap]
                overflow = rel_entries[ref_cap:]
                for i in range(0, len(overflow), 14):
                    chunks.append(overflow[i : i + 14])
            for j, chunk in enumerate(chunks):
                suffix = f"（{j + 1}/{len(chunks)}）" if len(chunks) > 1 else ""
                pages.append(
                    (
                        sec,
                        br,
                        f"{code} {br['title']}{suffix}",
                        None,
                        dict(chunk),
                    )
                )
            for i, it in enumerate(items, 1):
                key = it["id"]
                if key in seen or it.get("restricted"):
                    raise ValueError(f"{key} 重複IDまたは閲覧制限")
                seen.add(key)
                if (
                    not flat(it["label"])
                    or not flat(it["text"])
                    or flat(key) in (flat(it["label"]), flat(it["text"]))
                ):
                    raise ValueError(f"{key} 空欄または管理IDを項目名・本文に使用")
                toc.append([3, flat(it["label"]), len(pages) + 1])
                pages.append((sec, br, it["label"], it, i))
    return pages, toc


def shape_text(shape):
    if shape.has_text_frame:
        return flat(shape.text)
    if shape.has_table:
        return flat("".join(cell.text for cell in shape.table.iter_cells()))
    return ""


def bounds(shape):
    return fitz.Rect(
        shape.left.pt,
        shape.top.pt,
        shape.left.pt + shape.width.pt,
        shape.top.pt + shape.height.pt,
    )


def check_navigation(slide, pdf, targets, slide_numbers, fail):
    """Check the label and visible page number at each link, even for swapped links."""
    actual = {}
    labels = [s for s in slide.shapes if s.has_text_frame and s.text]
    for box in labels:
        for node in box._element.xpath(".//a:hlinkClick"):
            if node.get("action") != "ppaction://hlinksldjump":
                continue
            rid = node.get(qn("r:id"))
            target = (
                slide_numbers.get(slide.part.related_part(rid))
                if rid in slide.part.rels and not slide.part.rels[rid].is_external
                else None
            )
            if target not in targets or target in actual:
                fail("PPTX案内の重複または不正な遷移先")
                continue
            frame = bounds(box)
            actual[target] = frame
            if flat(box.text) != f"p.{target}":
                fail(f"PPTX案内の表示番号と遷移先が不一致 p.{target}")
            # Check the nearest text box to the left in the same row, also on two-column pages.
            left = [
                s for s in labels if abs(s.top.pt - frame.y0) < 1 and s.left < box.left
            ]
            label = max(left, key=lambda s: s.left, default=None)
            want = flat(targets[target]["label"])
            status = targets[target]["status"]
            has_own = any(not v.get("cross_reference") for v in targets.values())
            if len(targets) > 7 or (has_own and targets[target].get("cross_reference")):
                prefix = "▶" if status == "目次" else ("□" if status == "疑問" else "■")
                want = prefix + want
            else:
                tag = max(
                    (s for s in left if s != label), key=lambda s: s.left, default=None
                )
                if (
                    not tag
                    or flat(tag.text) != status
                    or flat(pdf.get_textbox(bounds(tag))) != status
                ):
                    fail(f"案内の確認区分が不一致 p.{target}")
            if label is None or flat(label.text) != want:
                fail(f"PPTX案内の項目名が不一致 p.{target}")
            elif want not in flat(pdf.get_textbox(bounds(label) + (-2, -2, 2, 2))):
                fail(f"PDF案内の項目名が不一致 p.{target}")
    if set(actual) != set(targets):
        fail("PPTX案内からのリンクが不足")
    links = [x for x in pdf.get_links() if x["kind"] == fitz.LINK_GOTO]
    if sorted(x["page"] + 1 for x in links) != sorted(targets):
        fail("PDF案内のリンク先または件数が不一致")
    for link in links:
        target = link["page"] + 1
        rect = link["from"]
        if (
            target not in actual
            or not rect.intersects(actual[target])
            or flat(pdf.get_textbox(rect)) != f"p.{target}"
        ):
            fail(f"PDF案内の表示番号と遷移先が不一致 p.{target}")


def check_content(slide, pdf, sec, br, item, index, fail):
    boxes = [
        (bounds(s), shape_text(s))
        for s in slide.shapes
        if s.has_text_frame or s.has_table
    ]
    native = "".join(t for _, t in boxes)
    rendered = flat(pdf.get_text())
    # A renamed two-column provenance table must not bypass the fallback check.
    metadata = {
        "確認区分",
        "対象時点",
        "出典",
        "根拠・該当箇所",
        "注記・補足",
        "参照リンク",
        "原典URL",
    }
    evidence_table = False
    for shape in slide.shapes:
        if shape.has_table:
            headings = {flat(row.cells[0].text) for row in shape.table.rows}
            if len(headings & metadata) >= 3 and shape.width.pt > pdf.rect.width / 2:
                evidence_table = True
    key = item["id"]
    badge = "事実" if item["status"] == "事実" else "未検証"
    crumb = flat(
        f"{br['code']} {sec['title']} › {br['title']}（{index}/{len(br['items'])}）› {item['label']}"
    )
    statement = (
        item["status"] != "疑問"
        and not (item.get("visual") or {}).get("type")
        and item.get("number") is None
    )
    # Header and footer checks are regional. The same words in a note cannot stand in for them.
    for name, rect, expected in (
        ("左上の項目名・位置", (0, 0, 842, 33), crumb),
        ("右上の区分", (842, 0, 960, 33), badge),
        ("本文", (0, 33, 960, 72), flat(item["text"])),
        ("管理ID", (595, 493, 810, 540), flat(key)),
    ):
        if name == "本文":
            candidates = [
                b for b, t in boxes if b.y0 >= 33 and b.y1 < (460 if statement else 101) and t == expected
            ]
            if len(candidates) != 1 or expected not in flat(
                pdf.get_textbox(candidates[0] + (-2, -2, 2, 2))
            ):
                fail(f"{key} 本文が欠落または重複")
            continue
        area = fitz.Rect(rect)
        text = "".join(t for b, t in boxes if (b.tl + b.br) * 0.5 in area)
        if text != expected or flat(pdf.get_textbox(area)) != expected:
            fail(f"{key} {name}が不一致")
    fields = [item.get("as_of"), item.get("note"), item.get("calculation")]
    if item["status"] == "疑問":
        for name in ("purpose", "checked", "request"):
            if not flat(item.get(name)):
                fail(f"{key} 疑問の{name}が空欄")
            fields.append(item.get(name))
        fields.extend(["確認の目的", *item.get("questions", [])])
    else:
        if not flat(item.get("source")):
            fail(f"{key} 出典が空欄")
        fields.extend([item.get("source"), item.get("locator")])
    visual = item.get("visual") or {}
    if visual.get("type") == "excerpt":
        if not slide._element.xpath(".//p:pic") or not pdf.get_image_info():
            fail(f"{key} 原資料画像なし")
    elif visual.get("type") in ("flow", "timeline"):
        for step in visual["steps"]:
            fields.extend([step["label"], step["text"]])
    elif visual.get("type") in ("line", "bar"):
        fields.extend(visual["labels"])
        if "total" in visual:
            fields.extend(visual.get("bases", []))
            fields.append(visual.get("total_source"))
            fields.append(format(visual["total"], ",").removesuffix(".0"))
        fields.append(visual.get("unit"))
        for value in visual["values"]:
            expected_number = (
                format(value, ",")
                if isinstance(value, int)
                else f"{value:,}".removesuffix(".0")
            )

            def normalized(text):
                return flat(text).replace("−", "-").replace(",", "")

            number = normalized(expected_number)
            if number not in {normalized(t) for _, t in boxes} or number not in {
                normalized(t) for t in pdf.get_text().splitlines()
            }:
                fail(f"{key} グラフの数値が不一致 {number}")
    for field in fields:
        if field and (flat(field) not in native or flat(field) not in rendered):
            fail(f"{key} 表示不一致 {field}")
    leftovers = {"出典・根拠の詳細", "補足問いなし", "未記入"}
    if not item.get("questions"):
        leftovers.add("補足問い")
    if (
        evidence_table
        or any(t in leftovers for _, t in boxes)
        or any(flat(line) in leftovers for line in pdf.get_text().splitlines())
    ):
        fail(f"{key} 出典だけの表または空の補足欄")
    url = item.get("url") or ""
    want = {unquote(url)} if url.startswith(("https://", "http://")) else set()
    uris = {unquote(x["uri"]) for x in pdf.get_links() if x["kind"] == fitz.LINK_URI}
    native_urls = set()
    for click in slide._element.xpath(".//a:hlinkClick"):
        rid = click.get(qn("r:id"))
        if rid not in slide.part.rels:
            fail(f"{key} PPTXリンク切れ")
        elif slide.part.rels[rid].is_external:
            native_urls.add(unquote(slide.part.rels[rid].target_ref))
    if want != uris or want != native_urls:
        fail(f"{key} 出典URLの欠落または不一致")


def verify(source, stem):
    register = read(source)
    pages = read(stem.with_suffix(".json"))
    slides = list(Presentation(stem.with_suffix(".pptx")).slides)
    numbers = {s.part: i for i, s in enumerate(slides, 1)}
    expected, toc = plan(register)
    md = stem.with_suffix(".md").read_text(encoding="utf-8")
    chunks = re.split(r"(?m)^## p\.(?=\d+ \|)", md)[1:]
    if len(chunks) != len(expected):
        raise ValueError("Markdownのページ数が不一致")
    errors = []
    with fitz.open(stem.with_suffix(".pdf")) as pdf:
        if not expected or len({len(pages), len(slides), len(pdf), len(expected)}) != 1:
            raise ValueError("入力、PPTX、PDF、ページ対応表の枚数が不一致")
        if [[level, flat(label), num] for level, label, num in pdf.get_toc()] != toc:
            errors.append("PDFしおりの階層・名称・遷移先が不一致")
        for num, (sec, br, title, item, position) in enumerate(expected, 1):
            slide, doc, page = slides[num - 1], pdf[num - 1], pages[num - 1]

            def fail(message, n=num):
                errors.append(f"p.{n} {message}")

            ids = [item["id"]] if item else []
            if (page["page"], page["branch"], page["title"], page["ids"]) != (
                num,
                br["code"],
                title,
                ids,
            ):
                fail("ページ対応表の順序・分類・タイトル・IDが不一致")
            notice = flat(register.get("notice"))
            if notice and (
                notice not in flat(doc.get_text())
                or notice not in "".join(shape_text(s) for s in slide.shapes)
            ):
                fail("管理表示の欠落")
            chunk = flat(chunks[num - 1])
            if not chunk.startswith(f"{num}|"):
                fail("Markdownのページ番号不一致")
            if not item:
                coverage = br["coverage"]
                if coverage not in flat(
                    doc.get_textbox(fitz.Rect(800, 30, 950, 65))
                ) or not any(
                    s.has_text_frame
                    and s.left.pt > 800
                    and s.top.pt < 60
                    and coverage in s.text
                    for s in slide.shapes
                ):
                    fail("分類案内の確認状況が不一致")
            if item:
                header = flat(f"{num}|{item['id']}|{item['status']}|{item['label']}")
                if (
                    not chunk.startswith(header)
                    or flat("- 本文: " + item["text"]) not in chunk
                ):
                    fail("Markdownの項目または本文が不一致")
                for key in ("record_ids", "question_id"):
                    if item.get(key) != page.get(key):
                        fail(f"ページ対応表の {key} が不一致")
                for evidence in item.get("evidence", []):
                    keys = ("id", "label", "source", "locator", "as_of", "note", "detail", "source_url")
                    row = "- 集約元　" + "　".join(str(evidence[k]) for k in keys if evidence.get(k))
                    if flat(row) not in chunk:
                        fail("集約元のIDと出典、留保が対応テキストと不一致")
                check_content(slide, doc, sec, br, item, position, fail)
            else:
                for target, it in position.items():
                    if (
                        flat(f"p.{target}｜{it['id']}｜{it['status']}｜{it['label']}")
                        not in chunk
                    ):
                        fail(f"Markdownの案内が不一致 p.{target}")
                check_navigation(slide, doc, position, numbers, fail)
    if errors:
        raise ValueError(f"{len(errors)} errors\n" + "\n".join(errors[:12]))
    print(
        f"照合済み　{len(pages)}頁、{sum(x[0] == 2 for x in toc)}分類、本文{sum(x[0] == 3 for x in toc)}件"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("register", type=Path)
    parser.add_argument("stem", type=Path)
    args = parser.parse_args()
    verify(args.register, args.stem)
