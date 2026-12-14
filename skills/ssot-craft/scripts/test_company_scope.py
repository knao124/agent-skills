from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import yaml

from research_register import TEMPLATES, compile_register, design, init, load_yaml


def branch(tree, code):
    return next(b for s in tree["sections"] for b in s["branches"] if b["code"] == code)


class CompanyScope(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.args = self.root, TEMPLATES / "company-core.yaml", "架空", "2026-01-01"

    def load(self):
        self.tree, self.doc = [
            load_yaml(self.root / "ssot" / (s + ".yaml")) for s in ("research_tree", "facts")
        ]

    def add(self, code):
        self.doc["facts"].append(
            dict(
                id="F1",
                slide_id="S-F1",
                domain=code.split(".")[0],
                branch=code,
                label="期間",
                value="集計期間は30日。",
                as_of="2026-01-01",
                updated_at="2026-01-01",
                source="架空の原本",
                source_check="テスト用",
                locator="p.1",
                epistemic="fact",
            )
        )

    def result(self):
        return compile_register(self.tree, self.doc, self.root)[0]

    def test_only_model_answered(self):
        init(*self.args, ["manufacturing"])
        self.load()
        b = branch(self.tree, "7.10")
        self.add("7.10")
        b["checks"][0].update(refs=["F1"], checked="日数表")
        b["review_note"] = "支払いから入金までを確認"
        result = branch(self.result(), "7.10")
        self.assertEqual(result["coverage"], "一部確認")
        self.assertIn(b["question"], [i["text"] for i in result["items"]])

    def test_only_parent_answered(self):
        init(*self.args, ["lease"])
        self.load()
        b = branch(self.tree, "7.10")
        self.add("7.10")
        b.update(refs=["F1"], checked="全社の期間表", review_note="全社を確認")
        result = branch(self.result(), "7.10")
        self.assertEqual(result["coverage"], "一部確認")
        self.assertNotIn(b["question"], [i["text"] for i in result["items"]])

    def test_missing_question(self):
        init(*self.args, ["restaurant", "deli"])
        self.load()
        branch(self.tree, "2.04")["checks"].pop()
        from research_review import check_review, snapshot

        audit = check_review(self.tree, self.doc, {"facts": []}, snapshot(self.doc), {})
        self.assertIn("採用した問いが設計時と異なる", audit["issues"])
        with self.assertRaisesRegex(ValueError, "deli-6"):
            self.result()

    def test_applicability_and_review_reasons(self):
        from company_scope import subjects
        from research_register import save_new, publish

        design(*self.args)
        folder = self.root / "design"
        scope = dict(project="架空", as_of="2026-01-01", company=["9.11"], businesses=[])
        (folder / "scope.yaml").write_text(yaml.safe_dump(scope))
        tree, as_of = subjects(folder)
        save_new(self.root, tree, tree["title"], as_of, "design")
        self.load()
        result = compile_register(self.tree, self.doc, self.root, deferred_reasons={"C/7.17": "対象月を照会中"})
        publish(self.root, *result)
        self.assertEqual(self.tree["deferred"]["C/7.17"]["reason"], "採否の理由が未記録")
        self.assertEqual(branch(result[0], "C.C9")["checks"][0]["applicability"], "上場会社の場合")
        text = (self.root / "views/coverage.md").read_text()
        self.assertIn("上場会社の場合", text)
        self.assertIn("対象月を照会中", text)

    def test_two_units_one_model(self):
        from company_scope import subjects
        from research_register import save_new

        design(*self.args, ["sms"])
        folder = self.root / "design"
        scope = dict(
            project="架空",
            as_of="2026-01-01",
            company=["7.10"],
            businesses=[
                dict(id=k, title=k, model="sms", include=["sms-1"]) for k in ("east", "west")
            ],
        )
        (folder / "scope.yaml").write_text(yaml.safe_dump(scope))
        tree, as_of = subjects(folder)
        save_new(self.root, tree, tree["title"], as_of, "design")
        self.load()
        self.add("east.B5")
        self.tree["selection"] = [dict(id="F1", branch="east.B5")]
        self.doc["facts"][0]["subject"] = "east"
        check = branch(self.tree, "east.B5")["checks"][0]
        check.update(refs=["F1"], answer="一部確認", checked="原本を確認", missing="再送分")
        self.assertEqual(branch(self.result(), "east.B5")["coverage"], "一部確認")
        check.update(answer="確認済")
        with self.assertRaises(ValueError):
            self.result()
        check.pop("missing")
        self.assertEqual(branch(self.result(), "east.B5")["coverage"], "一部確認")
        branch(self.tree, "east.B5")["review_note"] = "東部の明細との一致を確認"
        self.assertEqual(branch(self.result(), "east.B5")["coverage"], "確認済")
        group = branch(self.tree, "east.B5")
        for field in ("conflict", "missing", "checked", "answer", "refs"):
            group[field] = "未確認"
            with self.assertRaisesRegex(ValueError, "配下の問い"):
                self.result()
            del group[field]
        self.assertEqual(branch(self.result(), "west.B5")["coverage"], "未調査")
        self.assertEqual(branch(self.result(), "C.C4")["coverage"], "未調査")
        self.assertIn("west/B8", self.result()["deferred"])
        self.doc["facts"][0]["subject"] = "west"
        with self.assertRaisesRegex(ValueError, "根拠の対象"):
            self.result()
        self.doc["facts"][0]["subject"] = "east"
        self.doc["facts"].append(
            dict(
                self.doc["facts"][0],
                id="Q1",
                slide_id="SQ1",
                epistemic="open_question",
                label="未回答",
                value=check["question"],
                checked="未調査",
                decision_impact="根拠を確認",
                verification="集計明細",
            )
        )
        self.tree["selection"].append(dict(id="Q1", branch="east.B5"))
        self.assertEqual(branch(self.result(), "east.B5")["coverage"], "一部確認")
        scope["businesses"].pop()
        (folder / "scope.yaml").write_text(yaml.safe_dump(scope))
        with self.assertRaisesRegex(ValueError, "west"):
            self.result()

    def test_duplicate_evidence_and_exclusion(self):
        init(*self.args, ["lease"])
        self.load()
        self.add("7.10")
        b = branch(self.tree, "7.10")
        b.update(refs=["F1"], checked="照合")
        q = b["checks"][0]
        q.update(refs=["F1"], checked="照合")
        with self.assertRaisesRegex(ValueError, "reuse_reason"):
            self.result()
        q.update(refs=[], exclude_reason="賃貸取引なし")
        self.assertEqual(branch(self.result(), "7.10")["coverage"], "一部確認")
        b["review_note"] = "対象月の明細と照合"
        self.assertEqual(branch(self.result(), "7.10")["coverage"], "確認済")
        b.update(conflict="前期の明細が未解決")
        self.assertEqual(branch(self.result(), "7.10")["coverage"], "一部確認")

    def test_invalid_lens(self):
        from company_scope import subjects

        design(*self.args, ["sms"])
        folder = self.root / "design"
        scope = dict(
            project="架空",
            as_of="2026-01-01",
            company=["7.10"],
            businesses=[dict(id="east", title="東", model="sms", include=["sms-1", "sms-2"])],
        )
        (folder / "scope.yaml").write_text(yaml.safe_dump(scope))
        biz = load_yaml(folder / "business.yaml")
        biz["models"][0]["checks"][0]["lens"] = "B99"
        (folder / "business.yaml").write_text(yaml.safe_dump(biz))
        with self.assertRaisesRegex(ValueError, "sms-1"):
            subjects(folder)

    def test_event_checks_the_right_model(self):
        from company_scope import subjects

        f = self.root / "e.yaml"
        f.write_text(
            yaml.safe_dump(
                dict(
                    title="設備事故",
                    branches=[
                        dict(
                            title="稼働",
                            group="設備",
                            code="E01",
                            question="停止時間は何時間か。",
                            purpose="影響範囲",
                            request="日報",
                            models=["lease"],
                            cross_checks=["6.04"],
                        )
                    ],
                )
            )
        )
        design(*self.args, ["sms", "lease"], f)
        folder = self.root / "design"
        scope = dict(
            project="架空",
            as_of="2026-01-01",
            company=["7.10"],
            businesses=[
                dict(id="sms", title="配信", model="sms", include=["6.04"]),
                dict(id="asset", title="設備", model="lease", include=["lease-1"]),
            ],
        )
        (folder / "scope.yaml").write_text(yaml.safe_dump(scope))
        self.assertIn("E01/asset/6.04", subjects(folder)[0]["deferred"])

    def test_local_questions(self):
        from company_scope import subjects
        from research_register import save_new

        design(*self.args)
        folder = self.root / "design"
        q = dict(
            id="settle",
            lens="B5",
            title="精算",
            question="手数料はいくらか。",
            purpose="総額と純額を分ける。",
            request="精算書",
        )
        scope = dict(
            project="架空",
            as_of="2026-01-01",
            company=["7.10"],
            businesses=[
                dict(id="first", title="決済", include=[]),
                dict(id="second", title="小売", include=["2.07"]),
            ],
            additions={"first": [q]},
        )

        def read():
            (folder / "scope.yaml").write_text(yaml.safe_dump(scope))
            return subjects(folder)

        scope["businesses"][0]["additions"] = [q]
        with self.assertRaisesRegex(ValueError, "未定義キー"):
            read()
        del scope["businesses"][0]["additions"]
        tree, as_of = read()
        save_new(self.root, tree, tree["title"], as_of, "design")
        self.load()
        self.assertEqual(branch(self.result(), "first.B5")["checks"][0]["id"], "settle")
        self.assertNotIn("settle", str(branch(self.result(), "second.B5")))
        for field, value in [("lens", "C6"), ("id", "2.07"), ("refs", ["F1"]), ("purpose", "")]:
            scope["additions"] = {"first": [dict(q, **{field: value})]}
            with self.assertRaises(ValueError):
                read()
        scope["additions"] = {"typo": [q], "first": [q]}
        with self.assertRaises(ValueError):
            read()
        scope["additions"] = {"first": [dict(q, question="別の問い")]}
        read()
        with self.assertRaisesRegex(ValueError, "settle"):
            self.result()

    def test_duplicate_design_keys(self):
        from company_scope import load_design

        f = self.root / "scope.yaml"
        for duplicate in (
            "additions: {}\nadditions: {}",
            "additions:\n  pay: [fee]\n  pay: [cash]",
        ):
            f.write_text(duplicate)
            with self.assertRaisesRegex(ValueError, "キー重複"):
                load_design(f)
