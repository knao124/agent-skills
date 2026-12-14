import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml
from research_register import TEMPLATES, load_yaml
from research_review import check_review, snapshot
from test_research_register import example


class TestReview(unittest.TestCase):
    def setUp(self):
        self.tree = load_yaml(TEMPLATES / "general.yaml")
        self.tree["selection"] = [{"id": "F1", "branch": "1.01"}]
        self.doc = example()
        self.old = {"facts": [self.doc["facts"][0], {"id": "old"}]}
        self.frozen = snapshot(self.doc)
        self.review = {
            "boundaries": [
                {
                    "code": s["code"],
                    "axis": "担当部門",
                    "split": "部門異動",
                    "keep": "担当者交代",
                }
                for s in self.tree["sections"]
            ],
            "reviewer": "別担当",
            "gaps": "返品の記録を点検",
            "counterevidence": "訂正前後を照合",
            "resolution": "返品を独立した問いに追加",
            "open_findings": [],
            "migration": [
                {
                    "id": "old",
                    "status": "移行",
                    "refs": ["F2"],
                    "reason": "出典を再確認",
                }
            ],
        }
        self.review["revision"] = self.check()["revision"]

    def check(self):
        return check_review(self.tree, self.doc, self.old, self.frozen, self.review)

    def test_unexplained_deferral_blocks_handoff_only(self):
        row = {"status": "判断保留"}
        self.tree["deferred"] = {"C/7.17": row}
        for reason in ("", " 採否の理由が未記録 ", "   "):
            row["reason"] = reason
            self.review["revision"] = self.check()["revision"]
            self.assertIn("採否の理由が未記録 C/7.17", self.check()["issues"])
        self.review["deferred_reasons"] = {"C/7.17": "返済予定表の対象期間を確認中"}
        self.review["revision"] = self.check()["revision"]
        self.assertFalse(self.check()["issues"])
        self.assertEqual(self.check()["deferred_reasons"], self.review["deferred_reasons"])
        for bad in ({"C/7.17": "  "}, {"C/7.18": "対象が違う"}, []):
            self.review["deferred_reasons"] = bad
            self.review["revision"] = self.check()["revision"]
            self.assertTrue(self.check()["issues"])
        self.review.pop("deferred_reasons")
        row["reason"] = "決算日変更後の対象期間を照会中"
        self.review["revision"] = self.check()["revision"]
        self.assertFalse(self.check()["issues"])

    def test_retained_unselected(self):
        r = self.check()
        self.assertFalse(r["issues"])
        self.assertIn("F2", r["unused"])
        self.assertEqual(r["migration"]["F1"]["status"], "継続")

    def test_missing_map_and_dangling_target(self):
        for refs in ([], ["missing"]):
            self.review["migration"][0]["refs"] = refs
            self.assertEqual(self.check()["counts"]["unresolved"], 1)
        self.review["migration"] = []
        self.assertEqual(self.check()["counts"]["unresolved"], 1)

    def test_domain_changed(self):
        self.doc["facts"][1]["domain"] = "other"
        self.assertIn("収集時", self.check()["issues"][0])

    def test_restricted_downgrade(self):
        self.old["facts"][1]["restricted"] = True
        self.assertEqual(self.check()["counts"]["unresolved"], 1)

    def test_review_must_match(self):
        self.tree["sections"][0]["title"] = "再編"
        self.assertIn("版が", self.check()["issues"][0])
        self.review["open_findings"] = ["未処理"]
        self.review["boundaries"][0]["keep"] = "部門異動"
        self.review["counterevidence"] = ""
        self.assertEqual(len(self.check()["issues"]), 4)

    def test_cli(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "ssot"
            root.mkdir()
            for name, data in [
                ("facts", self.doc),
                ("research_tree", self.tree),
                ("review", self.review),
                ("previous", self.old),
            ]:
                (root / (name + ".yaml")).write_text(yaml.safe_dump(data))

            def run(*args):
                return subprocess.run(
                    [
                        sys.executable,
                        str(Path(__file__).with_name("research_register.py")),
                        tmp,
                        *args,
                    ],
                    check=False,
                    capture_output=True,
                    text=True,
                )

            handoff = ["--handoff", "--previous", root / "previous.yaml"]
            self.assertNotEqual(run("--handoff").returncode, 0)
            self.assertNotEqual(run(*handoff).returncode, 0)
            self.assertFalse((root.parent / "views").exists())
            self.assertEqual(run("--snapshot").returncode, 0)
            self.assertNotEqual(run("--snapshot").returncode, 0)
            result = run(*handoff)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("1.01/@", json.loads((root / "review_result.json").read_text())["issues"][-1])
            self.review["evidence_review"] = {"1.01/@": "原本の対象と設立日の記述を照合"}
            self.review["revision"] = self.check()["revision"]
            (root / "review.yaml").write_text(yaml.safe_dump(self.review))
            result = run(*handoff)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(
                json.loads((root / "review_result.json").read_text())["issues"]
            )
            self.assertTrue((root.parent / "views/register.json").exists())

            self.tree["selection"] = [{"id": "F3", "branch": "2.01"}]
            (root / "research_tree.yaml").write_text(yaml.safe_dump(self.tree))
            result = run(*handoff)
            self.assertNotEqual(result.returncode, 0)
            self.assertRegex(result.stderr, "F3: .*F2")
            self.assertTrue(json.loads((root / "review_result.json").read_text())["issues"])
