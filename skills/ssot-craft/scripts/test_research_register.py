"""Exercise a synthetic ledger without shipping any client material."""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from research_register import TEMPLATES, compile_register, init, load_yaml, publish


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
        self.d = example()

    def build(self):
        return compile_register(self.t, self.d, self.p)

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
        self.assertNotIn("GAP-1.01-scope", self.build()[1])

    def test_financial(self):
        financial(self.t, self.d)
        _, m, _ = self.build()
        self.assertEqual(
            [len(m[f"PL-2.02-{i}"]) for i in range(1, 5)], [15, 10, 10, 12]
        )
        self.d["facts"][-1]["number"] = 99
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
        folder = Path(sys.argv[2])
        folder.mkdir(parents=True, exist_ok=False)
        t = load_yaml(TEMPLATES / "general.yaml")
        t["sections"][0]["branches"][0]["review_note"] = "両拠点を照合"
        d = example()
        financial(t, d)
        publish(folder, *compile_register(t, d, folder))
    else:
        unittest.main()
