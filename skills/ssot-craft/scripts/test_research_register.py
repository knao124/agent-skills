"""Exercise a synthetic ledger without shipping any client material."""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from research_register import design, TEMPLATES, compile_register, init, load_yaml


def example():
    def item(key, branch, label, text, **kwargs):
        return dict(
            id=key,
            slide_id="S-" + key,
            domain=branch.split(".")[0],
            branch=branch,
            label=label,
            value=text,
            as_of="2024-06-30",
            updated_at="2024-06-30",
            source="架空の集計記録",
            source_check="動作確認専用",
            locator="明細表",
            epistemic=kwargs.pop("kind", "fact"),
            **kwargs,
        )

    rows = [
        item("F1", "1.01", "対象倉庫", "架空の東西2拠点の出荷記録を集計した。"),
        item(
            "F2",
            "2.01",
            "東倉庫の出荷",
            "東倉庫は40箱を出荷した。",
            number=40,
            unit="箱",
        ),
        item(
            "F3",
            "2.01",
            "西倉庫の出荷",
            "西倉庫は60箱を出荷した。",
            number=60,
            unit="箱",
            visual={
                "type": "bar",
                "labels": ["東倉庫", "西倉庫"],
                "refs": ["F2", "F3"],
            },
        ),
        item(
            "C1",
            "2.01",
            "出荷合計",
            "両拠点の出荷は100箱だった。",
            kind="calculation",
            input_refs=["F2", "F3"],
            number=100,
            unit="箱",
            formula="{F2}+{F3}",
        ),
        item(
            "U1",
            "2.01",
            "返品申告",
            "担当者は2箱が返品されたと説明した。",
            kind="unverified_claim",
        ),
        item(
            "Q1",
            "2.01",
            "返品の計上日",
            "当月に受け付けた返品は何箱か。",
            kind="open_question",
            checked="出荷台帳には返品の記録がない。",
            decision_impact="当月の純出荷数に含める返品を特定する。",
            verification="返品伝票と受領日を照合する。",
        ),
        item("R1", "2.01", "別冊限定", "非掲載テスト値", restricted=True),
        item(
            "A1",
            "2.01",
            "仮定",
            "想定した返品数",
            kind="assumption",
            number=5,
            unit="箱",
        ),
        item(
            "C2",
            "2.01",
            "試算",
            "仮定に基づく純出荷数",
            kind="calculation",
            formula="{C1}-{A1}",
            input_refs=["C1", "A1"],
            number=95,
            unit="箱",
        ),
        item("J1", "2.01", "提言", "拡大する。", kind="judgment"),
    ]
    return {
        "meta": {
            "schema_version": 2,
            "project_name": "架空の出荷調査",
            "as_of": "2024-06-30",
        },
        "facts": rows,
    }


def financial(tree, doc):
    b = {
        "code": "2.02",
        "title": "通期連結損益",
        "review_note": "架空の3期を照合",
        "pl": {
            "years": ["2021年", "2022年", "2023年"],
            "refs": [],
            "headlines": [
                "営業利益は3年間で90百万円から140百万円に増えた。",
                "2022年の営業利益は20百万円減少した。",
                "2023年の営業利益は70百万円増加した。",
                "売上高は毎年増加し、営業利益率は2022年に低下した。",
            ],
        },
    }
    tree["sections"][1]["branches"].append(b)
    for j, values in enumerate(
        [
            [900, 600, 300, 210, 90],
            [1100, 810, 290, 220, 70],
            [1400, 980, 420, 280, 140],
        ]
    ):
        refs = []
        for i, num in enumerate(values):
            key = f"F-{j}-{i}"
            refs.append(key)
            label = (
                b["pl"]["years"][j]
                + ["売上高", "売上原価", "粗利", "販管費", "営業利益"][i]
            )
            doc["facts"].append(
                dict(
                    doc["facts"][0],
                    id=key,
                    slide_id="S-" + key,
                    label=label,
                    value=f"{label}は{num}百万円。",
                    branch="2.02",
                    domain="2",
                    number=num,
                    unit="百万円",
                )
            )
        b["pl"]["refs"].append(refs)


class TestRegister(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name)
        self.t = load_yaml(TEMPLATES / "general.yaml")
        self.t["sections"][0]["branches"][0]["review_note"] = "対象拠点の全件を照合"
        self.t["sections"][1]["branches"][0]["question"] = (
            "当月に受け付けた返品は何箱か。"
        )
        self.d = example()

    def build(self):
        return compile_register(self.t, self.d, self.p)

    def test_calculation_keeps_each_source_and_limitation(self):
        from research_register import publish

        from datetime import date
        self.d["facts"][1].update(as_of=date(2024, 6, 30), source="月報", locator="表1", note="暫定値",
                                   source_url="https://example.org/report")
        self.d["facts"][2].update(source="月報", locator="表2", detail="返品を除く",
                                   source_url="https://example.org/report")
        reg, mapping, omitted = self.build()
        items = {i["id"]: i for s in reg["sections"] for b in s["branches"] for i in b["items"]}
        refs = items["C1"]["evidence"]
        self.assertEqual([r["id"] for r in refs], mapping["C1"])
        self.assertEqual([r["locator"] for r in refs[1:]], ["表1", "表2"])
        self.assertEqual(refs[1]["as_of"], "2024-06-30")
        self.assertEqual(refs[1]["note"], "暫定値")
        self.assertEqual(refs[2]["detail"], "返品を除く")
        publish(self.p, reg, mapping, omitted)
        md = (self.p / "views/coverage.md").read_text()
        self.assertIn("根拠 F3", md)
        self.assertNotIn("非掲載テスト値", md)

    def test_selection_is_independent_of_ledger(self):
        from copy import deepcopy

        base = self.d["facts"][0]
        base.pop("branch")
        self.d["facts"] = [
            dict(base, id=f"F{i}", slide_id=f"S{i}", label=f"記録{i}", value=f"対象{i}の記録。")
            for i in range(300)
        ]
        before = deepcopy(self.d)
        for start, branch in [(0, "1.01"), (100, "2.01")]:
            ids = {f"F{i}" for i in range(start, start + 100)}
            self.t["selection"] = [dict(id=k, branch=branch) for k in sorted(ids)]
            register, mapping, _ = self.build()
            self.assertEqual({k for refs in mapping.values() for k in refs}, ids)
            self.assertNotIn("対象299の記録。", str(register))
            self.assertEqual(self.d, before)
        self.t["selection"] = []
        register, mapping, _ = self.build()
        self.assertFalse(any(mapping.values()))
        self.assertTrue(all(b["coverage"] != "確認済" for s in register["sections"]
                            for b in s["branches"]))

    def test_selection_rejects_broken_references(self):
        self.d["facts"][0]["restricted"] = True
        for ids in [["F1"], ["missing"], ["F2", "F2"], ["C1"], ["F3"], ["J1"]]:
            self.t["selection"] = [dict(id=k, branch="2.01") for k in ids]
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                self.build()
        self.t["selection"] = [dict(id=k, branch="2.01") for k in ("F2", "F3", "C1")]
        self.build()

    def test_design_before_facts(self):
        event = self.p / "case.yaml"
        event.write_text("""code: '10'
title: 個別契約
branches:
- code: '10.01'
  group: 契約
  title: 契約の解除
  question: 解除日はいつか。
  purpose: 売上の計上期間を確認する。
  request: 契約書
  cross_checks: ['7.01']
""")
        args = self.p, TEMPLATES / "company-core.yaml", "架空会社", "2026-01-01", ["sms"]
        for bad in ["  refs: [F1]", "  checked: 確認済", "  review_note: 既読"]:
            other = self.p / "bad.yaml"
            other.write_text(event.read_text() + bad)
            with self.assertRaises(ValueError):
                design(*args, event=other)
        other.write_text(event.read_text().replace("7.01", "88.88"))
        with self.assertRaises(ValueError):
            design(*args, event=other)
        design(*args, event=event)
        doc = load_yaml(self.p / "design/events.yaml")
        self.assertEqual(doc["branches"][0]["cross_checks"], ["7.01"])
        biz = load_yaml(self.p / "design/business.yaml")
        co = load_yaml(self.p / "design/company.yaml")
        self.assertEqual([m["id"] for m in biz["models"]], ["sms"])
        codes = [b["code"] for d in [co, biz] for s in d["sections"] for b in s["branches"]]
        self.assertEqual(len(codes), len(set(codes)))
        self.assertEqual(len(codes), 94)
        self.assertNotIn("2.06", [b["code"] for s in co["sections"] for b in s["branches"]])
        self.assertFalse((self.p / "ssot/facts.yaml").exists())
        self.assertFalse((self.p / "views").exists())
        with self.assertRaises(ValueError):
            design(*args, event=event)

    def test_company_lenses(self):
        from collections import Counter
        from research_register import MODELS
        args = self.p, TEMPLATES / "company-core.yaml", "架空会社", "2026-01-01", MODELS
        design(*args)
        docs = [load_yaml(self.p / f"design/{name}.yaml") for name in ("company", "business")]
        for doc, n in zip(docs, (9, 8)):
            self.assertEqual(len(doc["lenses"]), n)
            self.assertEqual(Counter(k for row in doc["lenses"] for k in row["primary"]),
                             Counter(b["code"] for s in doc["sections"] for b in s["branches"]))
        models = docs[1]["models"]
        self.assertEqual({m["id"] for m in models}, set(MODELS))
        checks = {c["id"]: c for m in models for c in m["checks"]}
        self.assertTrue(all(c["lens"].startswith("B") for c in checks.values()))
        self.assertEqual({c["lens"] for c in checks.values() if c["base"] == "7.10"}, {"B8"})
        self.assertEqual(checks["sms-7"]["lens"], "B6")
        init(*args)
        tree = load_yaml(self.p / "ssot/research_tree.yaml")
        reg, _, _ = compile_register(tree, load_yaml(self.p / "ssot/facts.yaml"), self.p)
        actual = [c["id"] for s in reg["sections"] for b in s["branches"] for c in b.get("checks", [])]
        self.assertCountEqual(actual, checks.keys())

    def test_combined_models(self):
        template = TEMPLATES / "company-core.yaml"
        init(self.p, template, "架空会社", "2026-01-01", ["sms", "lease", "projects"])
        tree = load_yaml(self.p / "ssot/research_tree.yaml")
        data = load_yaml(self.p / "ssot/facts.yaml")
        reg, _, _ = compile_register(tree, data, self.p)
        branches = [b for s in reg["sections"] for b in s["branches"]]
        self.assertEqual(len(reg["sections"]), 9)
        self.assertEqual({b["coverage"] for b in branches}, {"未調査"})
        self.assertEqual(sum(len(b["checks"]) for b in branches if "checks" in b), 24)
        with self.assertRaises(ValueError):
            init(self.p, template, "架空会社", "2026-01-01", ["sms", "sms"])

    def test_scope(self):
        reg, m, _ = self.build()
        self.assertEqual(set(m), {"F1", "F2", "F3", "C1", "U1", "Q1"})
        self.assertNotIn("非掲載テスト値", str(reg))
        self.assertNotIn("{F2}", str(reg))
        self.assertIn("40+60 ＝ 100箱", str(reg))
        self.assertEqual(
            [s["branches"][0]["coverage"] for s in reg["sections"]],
            ["確認済", "一部確認"],
        )

    def test_branch_conflict_survives_review(self):
        b = self.t["sections"][0]["branches"][0]
        b.update(answer="一部確認", checked="原表", conflict="元帳と不一致", missing="確定値", refs=["F1"])
        reg, mapping, _ = self.build()
        result = reg["sections"][0]["branches"][0]
        self.assertEqual(result["coverage"], "一部確認")
        self.assertEqual("原表", result["response"]["checked"])
        self.assertEqual("元帳と不一致", result["response"]["conflict"])
        gap = next(it for it in result["items"] if it["id"] == "GAP-1.01")
        self.assertIn("未確認　確定値　矛盾　元帳と不一致", gap["checked"])
        self.assertIn("GAP-1.01", mapping)
        b["answer"] = "確認済"
        with self.assertRaises(ValueError):
            self.build()
        del b["answer"]
        b["checked"] = "未調査"
        with self.assertRaises(ValueError):
            self.build()

    def test_review_reset_and_unstarted(self):
        b = self.t["sections"][0]["branches"][0]
        b["checked"] = "未調査"
        self.assertEqual(self.build()[0]["sections"][0]["branches"][0]["coverage"], "未調査")
        b.update(refs=["F1"], checked="原表")
        b.pop("review_note")
        reg, mapping, _ = self.build()
        self.assertIn("GAP-1.01", mapping)
        self.assertEqual(reg["sections"][0]["branches"][0]["coverage"], "一部確認")

    def test_both_limitations(self):
        for note, expected in [("", "未確定"), ("未確定", "未確定"), ("速報", "速報　未確定")]:
            self.d["facts"][0].update(note=note, detail="未確定")
            self.assertEqual(self.build()[0]["sections"][0]["branches"][0]["items"][0]["note"], expected)

    def test_gap(self):
        self.d["facts"] = []
        reg, m, _ = self.build()
        self.assertEqual(len(m), 2)
        for s in reg["sections"]:
            self.assertEqual(s["branches"][0]["coverage"], "未確認")
            self.assertTrue(s["branches"][0]["items"][0]["purpose"])

    def test_unreviewed(self):
        self.t["sections"][0]["branches"][0].pop("review_note")
        self.assertIn("GAP-1.01", self.build()[1])

    def test_invalid(self):
        for i, k, v in [
            (0, "branch", "9.99"),
            (0, "domain", "2"),
            (0, "source", "不明"),
            (0, "locator", "未確認"),
            (3, "value", "合計は999箱。"),
            (1, "restricted", True),
            (3, "number", 101),
            (4, "id", "F1"),
            (5, "decision_impact", ""),
            (2, "visual", {"type": "line", "refs": ["F3", "R1"], "labels": ["A", "B"]}),
        ]:
            with self.subTest(k=k):
                self.d = example()
                self.d["facts"][i][k] = v
                with self.assertRaises(ValueError):
                    self.build()

    def test_partial_check(self):
        branch = self.t["sections"][0]["branches"][0]
        branch["checks"] = [
            {
                "id": "scope",
                "label": "対象地域",
                "question": "どこまで含むか。",
                "purpose": "集計対象を決める。",
                "request": "地域一覧",
                "refs": [],
            }
        ]
        self.assertIn("GAP-1.01-scope", self.build()[1])
        branch["checks"][0]["refs"] = ["F1"]
        with self.assertRaises(ValueError):
            self.build()
        branch["checks"][0]["checked"] = "原本を確認"
        self.assertNotIn("GAP-1.01-scope", self.build()[1])

    def test_unrelated_evidence(self):
        b = self.t["sections"][0]["branches"][0]
        check = dict(id="speed", label="出荷時間", question="何時間か。", purpose="遅延を測る。", request="出荷記録")
        b["checks"] = [check]
        def state():
            return self.build()[0]["sections"][0]["branches"][0]["coverage"]
        self.assertEqual(state(), "未確認")
        check["checked"] = "未調査"
        self.assertEqual(state(), "未調査")
        b["checks"].append(dict(check, id="area", label="範囲", question="どの倉庫か。", checked="倉庫一覧", refs=["F1"]))
        self.assertEqual(state(), "一部確認")
        check["exclude_reason"] = "時間計測は調査対象外"
        self.assertEqual(state(), "確認済")
        check["refs"] = ["F1"]
        with self.assertRaises(ValueError):
            self.build()

    def test_financial(self):
        financial(self.t, self.d)
        _, m, _ = self.build()
        self.assertEqual(
            [len(m[f"PL-2.02-{i}"]) for i in range(1, 5)], [15, 10, 10, 12]
        )
        self.d["facts"][-1]["number"] = 99
        with self.assertRaises(ValueError):
            self.build()

    def test_wrong_evidence(self):
        for index, attr, value in [
            (0, "source_check", "原本未入手"),
            (2, "number", 1234),
            (1, "unit", "円"),
            (3, "value", "100件のうち計5400箱。"),
            (5, "questions", [{"restricted": "別冊限定"}]),
            (5, "questions", ["非掲載テスト値"]),
            (
                2,
                "visual",
                {"type": "bar", "labels": ["東", "西"], "refs": ["F3", "F3"]},
            ),
        ]:
            with self.subTest(attr=attr):
                self.d = example()
                self.d["facts"][index][attr] = value
                with self.assertRaises(ValueError):
                    self.build()

    def test_wrong_units(self):
        self.d["facts"][1].update(unit="円", value="合計40円。")
        with self.assertRaisesRegex(ValueError, "加減算"):
            self.build()

    def test_independent_gap(self):
        self.t["sections"][1]["branches"][0]["question"] = "倉庫間の移送分は含むか。"
        self.assertIn("GAP-2.01", self.build()[1])

    def test_period_and_titles(self):
        financial(self.t, self.d)
        pl = self.t["sections"][1]["branches"][1]["pl"]
        pl["headlines"][0] = "来年の営業利益は100億円になる。"
        self.assertNotIn("100億円", str(self.build()[0]))
        pl["refs"].reverse()
        with self.assertRaisesRegex(ValueError, "期間"):
            self.build()

    def test_rounding(self):
        financial(self.t, self.d)
        pl = self.t["sections"][1]["branches"][1]["pl"]
        self.d["facts"][-5].update(number=1401, value="売上高は1401百万円。")
        with self.assertRaises(ValueError):
            self.build()
        pl["rounding_allowance"] = 1
        with self.assertRaises(ValueError):
            self.build()
        pl["note"] = "公表値は百万円単位のため1百万円の端数差がある。"
        self.assertEqual(
            self.build()[0]["sections"][-1]["branches"][-1]["items"][0]["visual"][
                "rounding_allowance"
            ],
            1,
        )
        pl["rounding_allowance"] = 2
        with self.assertRaises(ValueError):
            self.build()

    def test_heading_and_provenance(self):
        from fact_demo import example_company

        for attr, value in [
            ("source", "別資料"),
            ("as_of", "2021-12-31"),
            ("epistemic", "unverified_claim"),
        ]:
            self.t, self.d = example_company()
            self.d["facts"][1][attr] = value
            with self.assertRaises(ValueError):
                self.build()
        self.t, self.d = example_company()
        self.d["facts"][0]["visual"]["headline"] = "2014年に開業した。"
        with self.assertRaisesRegex(ValueError, "集約見出し"):
            self.build()

    def test_changed_volume(self):
        from fact_demo import example_company

        for mode in ["sum", "swap", "pct"]:
            self.t, self.d = example_company()
            rows = {r["id"]: r for r in self.d["facts"]}
            vis = rows["W0"]["visual"]
            if mode == "sum":
                rows["W1"].update(value="66万箱", number=66)
                vis["headline"] = vis["headline"].replace("56万箱", "66万箱")
            if mode == "swap":
                vis["headline"] = "西倉庫が84万箱、東倉庫が56万箱だった。"
            if mode == "pct":
                rows["Y0"].update(
                    epistemic="calculation",
                    input_refs=["W0", "Y2"],
                    formula="{W0}/{Y2}",
                    unit="%",
                    value="0.6%",
                    number=0.6,
                )
                del rows["Y0"]["visual"]
            with self.assertRaises(ValueError):
                self.build()

    def test_demo(self):
        from fact_demo import example_company

        self.t, self.d = example_company()
        reg, m, _ = self.build()
        self.assertEqual(len(m), 13)
        self.assertEqual(
            reg["sections"][1]["branches"][0]["items"][0]["id"], "PL-3.01-1"
        )
        self.assertEqual(
            reg["sections"][2]["branches"][0]["related"], ["PL-3.01-1", "SEG-A"]
        )
        self.assertEqual(
            set().union(*map(set, m.values())), {r["id"] for r in self.d["facts"]}
        )
        self.assertNotIn("W1", m)
        self.assertEqual(m["W0"], ["W0", "W1", "Y2"])
        self.assertEqual(
            [b["coverage"] for b in reg["sections"][1]["branches"]],
            ["確認済", "確認済", "一部確認", "未確認"],
        )
        self.d["facts"][1]["restricted"] = True
        with self.assertRaises(ValueError):
            self.build()

    def test_company(self):
        init(self.p, TEMPLATES / "company-analysis.yaml", "例", "2024-06-30")
        t = load_yaml(self.p / "ssot/research_tree.yaml")
        d = load_yaml(self.p / "ssot/facts.yaml")
        self.assertEqual(len(t["sections"]), 8)
        self.assertEqual(len(compile_register(t, d, self.p)[1]), 71)
        with self.assertRaises(ValueError):
            init(self.p, TEMPLATES / "general.yaml", "例", "2024-06-30")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--demo":
        from fact_demo import create

        create(Path(sys.argv[2]))
    else:
        unittest.main()
