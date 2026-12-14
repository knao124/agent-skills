"""Exercise the standard design → ledger → coverage flow on synthetic cases."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from company_scope import subjects
from evidence_scope import evidence_parts
from research_register import TEMPLATES, compile_register, design, load_yaml, publish, save_new


class EvidenceRequirements(unittest.TestCase):
    def prepare(self, model, question, fixed, parts=None):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        day = "2025-04-01"
        design(self.root, TEMPLATES / "company-core.yaml", "架空案件", day, [model])
        scope = dict(project="架空案件", as_of=day, company=["7.01"],
                     businesses=[dict(id="unit", title="事業", model=model, include=[question])],
                     requirements={"unit/" + question: dict(fixed=fixed, parts=parts or {})})
        folder = self.root / "design"
        (folder / "scope.yaml").write_text(yaml.safe_dump(scope))
        tree, _ = subjects(folder)
        save_new(self.root, tree, "架空案件", day, "design")
        self.tree = load_yaml(self.root / "ssot/research_tree.yaml")
        self.doc = load_yaml(self.root / "ssot/facts.yaml")
        self.b = self.tree["sections"][1]["branches"][0]
        self.q = self.b["checks"][0]
        self.b["review_note"] = "対象範囲を照合"

    def record(self, key, **dims):
        self.doc["facts"].append(dict(
            id=key, slide_id="S-"+key, subject="unit", domain="unit", dimensions=dims,
            label="原表"+key, value="原表に記載された値を確認した。", source="架空の原表",
            locator="行"+key, source_check="原表で確認", epistemic="fact",
            as_of="2025-04-01", updated_at="2025-04-01"))
        self.tree["selection"].append(dict(id=key, branch=self.b["code"]))

    def run_case(self):
        self.result = compile_register(self.tree, self.doc, self.root)
        return self.result[0]["sections"][1]["branches"][0]

    def test_manufacturing_plan_is_not_an_order(self):
        self.prepare("manufacturing", "manufacturing-7", {"根拠": "注文書"})
        self.record("A", 根拠="販売計画")
        self.q.update(answer="確認済", checked="販売計画を確認", refs=["A"])
        with self.assertRaisesRegex(ValueError, "根拠条件"):
            self.run_case()
        self.q.update(answer="未確認", refs=[])
        result = self.run_case()
        self.assertEqual(result["coverage"], "未確認")
        self.assertIn("A", self.result[1])

    def test_restaurant_comparable_outlets(self):
        self.prepare("restaurant", "restaurant-8", {"母集団": "全期間営業店"},
                     {"前年": {"年度": "前期"}, "当年": {"年度": "当期"}})
        self.record("A", 母集団="全期間営業店", 年度="前期")
        self.record("B", 母集団="全店舗", 年度="当期")
        self.record("C", 母集団="全期間営業店", 年度="当期")
        self.q.update(checked="原表を確認", refs=["A","B"], answer="確認済")
        with self.assertRaisesRegex(ValueError, "根拠条件"):
            self.run_case()
        self.q.update(refs=["A"])
        with self.assertRaisesRegex(ValueError, "当年"):
            self.run_case()
        self.q.update(answer="一部確認", missing="当期分")
        self.assertEqual(self.run_case()["coverage"], "一部確認")
        publish(self.root, *self.result)
        self.assertIn("当年　直接根拠なし", (self.root/"views/coverage.md").read_text())
        self.q.update(answer="確認済", refs=["A","C"], missing="")
        self.assertEqual(self.run_case()["coverage"], "確認済")
        self.q["requirements"]["fixed"] = {}
        with self.assertRaisesRegex(ValueError, "不一致"):
            self.run_case()

    def test_market_scope_and_vintage(self):
        self.prepare("sms", "3.01", {"母集団": "市場全体", "区分": "実績"})
        for i, dims in enumerate([dict(母集団="自社", 区分="実績"),
                                  dict(母集団="市場全体", 区分="推計"),
                                  dict(母集団="市場全体")]):
            key = "A"+str(i)
            self.record(key, **dims)
            self.q.update(checked="市場統計", refs=[key], answer="確認済")
            with self.assertRaisesRegex(ValueError, "根拠条件"):
                self.run_case()

    def test_unrelated_industry_and_overlapping_definitions(self):
        self.prepare("projects", "projects-2", {"到達点": "利用者の検収"})
        self.record("A", 到達点="開発完了")
        self.q.update(answer="確認済", checked="完了報告", refs=["A"])
        with self.assertRaisesRegex(ValueError, "根拠条件"):
            self.run_case()
        for rule in [{}, {"fixed":{"a":" "}}, {"fixed":{"a":"b"},"parts":{"x":{"a":"c"}}},
                     {"parts":{"都市":{"市":"北"},"地区":{"区":"南"}}}]:
            with self.assertRaises(ValueError):
                evidence_parts(rule)

    def test_attribute_integrity(self):
        from evidence_scope import match_evidence
        rule = {"fixed": {"対象": "全域"}}
        rows = {
            "a": dict(epistemic="fact", dimensions={"対象":"一区"}),
            "b": dict(epistemic="calculation", dimensions={"対象":"全域"}, input_refs=["a"]),
            "c": dict(epistemic="calculation", dimensions={"対象":"全域"}, input_refs=["b"]),
        }
        with self.assertRaisesRegex(ValueError, "算出入力"):
            match_evidence(rule, ["c"], rows)
        rows["a"].update(unit="円", dimensions={"対象":"全域","unit":"人"})
        with self.assertRaisesRegex(ValueError, "矛盾"):
            match_evidence(rule, ["c"], rows)
        rows["a"]["dimensions"]["unit"] = "円"
        self.assertEqual(match_evidence(rule, ["c"], rows), {"回答":["c"]})

    def test_duplicate_dimension_keys(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/"facts.yaml"
            path.write_text("dimensions: {区分: 推計, 区分: 実績}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "キー重複"):
                load_yaml(path)
