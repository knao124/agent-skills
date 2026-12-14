"""End-to-end regression checks. Requires the renderer dependencies and LibreOffice."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import fitz
from pptx import Presentation
from pptx.oxml.ns import qn

from check_fact_pages import verify
from render_fact_deck import build_fact_deck


def sample():
    items = [
        {
            "id": "F-1",
            "label": "拠点別の出荷数",
            "status": "事実",
            "text": "西倉庫は60箱を出荷した。",
            "source": "月次集計",
            "locator": "出荷明細",
            "url": "https://example.org/source",
            "visual": {
                "type": "bar",
                "labels": ["東倉庫", "西倉庫"],
                "values": [40, 60],
                "unit": "箱",
            },
        },
        {
            "id": "Q-1",
            "label": "返品の計上日",
            "status": "疑問",
            "text": "返品は何日に計上したか。",
            "purpose": "当月の純出荷数を求める。",
            "checked": "出荷明細には返品の記録がない。",
            "request": "返品伝票を確認する。",
            "questions": ["受領日はいつか。"],
        },
    ]
    branch = {
        "code": "1.01",
        "title": "出荷と返品",
        "coverage": "一部確認",
        "items": items,
    }
    return {
        "title": "架空の倉庫調査",
        "notice": "社内限り",
        "sections": [{"code": "1", "title": "実績", "branches": [branch]}],
    }


class PageAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.source = Path(tmp.name) / "register.json"
        cls.stem = Path(tmp.name) / "book"
        cls.source.write_text(json.dumps(sample(), ensure_ascii=False), encoding="utf8")
        build_fact_deck(cls.source, cls.stem)
        cls.initial = {
            path: path.read_bytes()
            for path in Path(tmp.name).glob("*")
            if path.is_file()
        }

    def setUp(self):
        for path, data in self.initial.items():
            path.write_bytes(data)

    def test_rendered_pair(self):
        verify(self.source, self.stem)

    def test_cross_reference(self):
        data = sample()
        first = data["sections"][0]["branches"][0]
        first["related"] = ["F-2"]
        second = {
            **first,
            "code": "1.02",
            "title": "別分類",
            "related": ["F-1"],
            "items": [{**first["items"][0], "id": "F-2", "label": "比較対象"}],
            "coverage": "確認済",
        }
        data["sections"][0]["branches"].append(second)
        self.source.write_text(json.dumps(data), encoding="utf8")
        build_fact_deck(self.source, self.stem)
        verify(self.source, self.stem)
        with fitz.open(self.stem.with_suffix(".pdf")) as pdf:
            self.assertEqual(len(pdf), 5)
            self.assertEqual({x["page"] for x in pdf[0].get_links()}, {1, 2, 4})
            self.assertEqual({x["page"] for x in pdf[3].get_links()}, {1, 4})

    def test_unresearched(self):
        data = sample()
        branch = data["sections"][0]["branches"][0]
        branch["coverage"] = "未調査"
        branch["items"] = [dict(branch["items"][1], checked="未調査")]
        self.source.write_text(json.dumps(data), encoding="utf8")
        build_fact_deck(self.source, self.stem)
        verify(self.source, self.stem)
        with fitz.open(self.stem.with_suffix(".pdf")) as pdf:
            self.assertIn("未調査", pdf.get_toc()[1][1])

    def test_bad_chart(self):
        data = sample()
        data["sections"][0]["branches"][0]["items"][0]["visual"]["values"][1] = 62
        self.source.write_text(json.dumps(data), encoding="utf8")
        self.reject("グラフの数値")

    def test_split_navigation(self):
        data = sample()
        branch = data["sections"][0]["branches"][0]
        question = branch["items"][1]
        branch["items"].extend(
            {**question, "id": f"Q-{i}", "label": f"返品{i}"} for i in range(2, 16)
        )
        self.source.write_text(json.dumps(data), encoding="utf8")
        build_fact_deck(self.source, self.stem)
        verify(self.source, self.stem)

    def reject(self, reason):
        with self.assertRaisesRegex(ValueError, reason):
            verify(self.source, self.stem)

    def test_record_and_question_mapping(self):
        data = sample()
        fact, gap = data["sections"][0]["branches"][0]["items"]
        fact["record_ids"] = ["east", "west", "sum"]
        gap["question_id"] = "1.01/returns"
        fact["evidence"] = [dict(id=k, source="年報", locator="別表"+k) for k in fact["record_ids"]]
        fact["visual"].update(total=100, total_source="年報 総数")
        fact["note"] = fact["locator"]
        self.source.write_text(json.dumps(data, ensure_ascii=False))
        build_fact_deck(self.source,self.stem)
        verify(self.source,self.stem)
        path = self.stem.with_suffix(".json")
        original = path.read_text()
        for i, key in [(1,"record_ids"),(2,"question_id")]:
            pages=json.loads(original)
            del pages[i][key]
            path.write_text(json.dumps(pages))
            self.reject(key)
        path.write_text(original)
        md = self.stem.with_suffix(".md")
        md.write_text(md.read_text().replace("別表west","消失"))
        self.reject("集約元")

    def test_pptx_swapped_links(self):
        path = self.stem.with_suffix(".pptx")
        doc = Presentation(path)
        a, b = doc.slides[0]._element.xpath(".//a:hlinkClick")
        key = qn("r:id")
        old = a.get(key)
        a.set(key, b.get(key))
        b.set(key, old)
        doc.save(path)
        self.reject("PPTX案内")

    def test_wrong_nav_status(self):
        path = self.stem.with_suffix(".pptx")
        doc = Presentation(path)
        next(
            box
            for box in doc.slides[0].shapes
            if box.has_text_frame and box.text == "疑問"
        ).text = "事実"
        doc.save(path)
        self.reject("案内の確認区分")

    def test_pdf_swapped_links(self):
        with fitz.open(self.stem.with_suffix(".pdf")) as doc:
            page = doc[0]
            a, b = page.get_links()
            a["page"], b["page"] = b["page"], a["page"]
            page.update_link(a)
            page.update_link(b)
            doc.saveIncr()
        self.reject("PDF案内")

    def test_pdf_wrong_bookmark(self):
        with fitz.open(self.stem.with_suffix(".pdf")) as doc:
            toc = doc.get_toc()
            toc[-1][2] = 1
            doc.set_toc(toc)
            doc.saveIncr()
        self.reject("しおり")

    def test_pptx_missing_fields(self):
        path = self.stem.with_suffix(".pptx")
        for i, field, reason in (
            (1, "F-1", "管理ID"),
            (1, "西倉庫は60箱を出荷した。", "本文"),
            (1, "月次集計", "表示不一致"),
            (1, "事実", "右上"),
            (2, "当月の純出荷数を求める。", "表示不一致"),
            (2, "返品伝票を確認する。", "表示不一致"),
            (2, "受領日はいつか。", "表示不一致"),
        ):
            with self.subTest(field=field):
                path.write_bytes(self.initial[path])
                doc = Presentation(path)
                for shape in doc.slides[i].shapes:
                    if shape.has_text_frame and field in shape.text:
                        shape.text = shape.text.replace(field, "")
                doc.save(path)
                self.reject(reason)

    def test_pdf_missing_source_url(self):
        with fitz.open(self.stem.with_suffix(".pdf")) as doc:
            page = doc[1]
            for link in page.get_links():
                page.delete_link(link)
            doc.saveIncr()
        self.reject("出典URL")

    def test_empty_blocks(self):
        path = self.stem.with_suffix(".pptx")
        for field in ("補足問いなし", "出典・根拠の詳細"):
            with self.subTest(field=field):
                path.write_bytes(self.initial[path])
                doc = Presentation(path)
                doc.slides[2].shapes.add_textbox(
                    0, 2000000, 3000000, 200000
                ).text = field
                doc.save(path)
                self.reject("空の補足欄")

    def test_item_id_as_heading(self):
        reg = sample()
        reg["sections"][0]["branches"][0]["items"][0]["text"] = "F-1"
        self.source.write_text(json.dumps(reg), encoding="utf8")
        self.reject("管理IDを項目名")

    def test_md_body_changed(self):
        path = self.stem.with_suffix(".md")
        path.write_text(path.read_text().replace("西倉庫は60箱", "西倉庫は70箱"))
        self.reject("Markdownの項目または本文")

    def test_pdf_redacted_badge(self):
        with fitz.open(self.stem.with_suffix(".pdf")) as doc:
            page = doc[1]
            page.add_redact_annot(fitz.Rect(845, 5, 930, 31))
            page.apply_redactions()
            doc.saveIncr()
        self.reject("右上の区分")

    def test_map_wrong_title(self):
        path = self.stem.with_suffix(".json")
        data = json.loads(path.read_text())
        data[1]["title"] = "他の項目"
        path.write_text(json.dumps(data))
        self.reject("ページ対応表")


if __name__ == "__main__":
    unittest.main()
