"""The same synthetic example should work with three different starting points."""

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml
from iterate import inspect, markdown, run
from render_views import run_render_or_check, study_fields, validate
from research_register import TEMPLATES, init
from test_research_register import example


class Iteration(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        self.ssot = self.project / "ssot"
        self.ssot.mkdir()
        self.data = example()
        for f in self.data["facts"]:
            for field in ["branch", "domain", "slide_id", "visual"]:
                f.pop(field, None)
        self.q = {
            "code": "boxes",
            "title": "出荷実績",
            "question": "両拠点で何箱出荷したか。",
            "purpose": "売上の対象数を知る。",
            "request": "出荷台帳",
            "answer": "未調査",
            "checked": "未調査",
            "refs": [],
        }
        self.tree = {
            "title": "架空の出荷調査",
            "as_of": "2024-06-30",
            "selection": [],
            "sections": [{"code": "S", "title": "出荷", "branches": [self.q]}],
        }
        self.story = {
            "beats": [
                {
                    "id": "B1",
                    "core_message": "新規出店が寄与したのかもしれない。",
                    "needs": ["既存店の寄与はどの程度か。"],
                }
            ]
        }

    def save(self, name, doc):
        p = self.ssot / (name + ".yaml")
        p.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False))
        return p

    def populate(self):
        self.q.update(
            refs=["C1"],
            answer="確認済",
            finding="合計は100箱。",
            checked="年報と拠点明細を突合",
            context=["F1"],
            review_note="出荷台帳を確認",
        )
        self.tree["selection"] = [{"id": i, "branch": "boxes"} for i in ("F1", "F2", "F3", "C1")]
        self.tree["synthesis"] = [
            {
                "id": "total",
                "question": "出荷規模はどの程度か。",
                "finding": "100箱",
                "question_refs": ["boxes/@"],
            }
        ]
        self.story["beats"][0]["question_refs"] = ["@total"]
        self.save("facts", self.data)
        self.save("research_tree", self.tree)
        self.save("thesis", self.story)

    def test_reference_walkthrough(self):
        guide = Path(__file__).resolve().parents[1] / "references/iteration.md"
        story, tree, facts, synthesis = [
            yaml.safe_load(block) for block in re.findall(r"```yaml\n(.*?)```", guide.read_text(), re.DOTALL)
        ]
        self.save("thesis", story)
        run(self.project, checkpoint=True)
        self.save("research_tree", tree)
        self.assertEqual(len(run(self.project)["questions"]), 2)
        self.save("facts", facts)
        self.assertEqual(run(self.project)["unused"], ["F1"])
        tree.update(synthesis, selection=[{"id": "F1", "branch": "volume"}])
        tree["sections"][0]["branches"][0].update(
            refs=["F1"],
            checked="出荷年報2025年版 p.2",
            finding="2025年は120箱。",
            answer="一部確認",
            missing="前年の出荷数",
        )
        story["beats"][0]["question_refs"] = ["@change"]
        self.save("research_tree", tree)
        self.save("thesis", story)
        report = run(self.project)
        self.assertEqual(report["links"]["B1"]["records"], ["F1"])
        self.assertIn("前年の出荷数", markdown(report))

    def test_story_alone_then_tree(self):
        self.save("thesis", self.story)
        self.assertIn("既存店", markdown(run(self.project, checkpoint=True)))
        self.save("research_tree", self.tree)
        self.story["beats"][0]["question_refs"] = ["boxes/@"]
        self.save("thesis", self.story)
        report = run(self.project)
        self.assertIn("Q/boxes/@", report["changed"])
        self.assertIn("未調査", markdown(report))

    def test_tree_alone(self):
        self.save("research_tree", self.tree)
        self.assertEqual(inspect(self.project)[1]["questions"]["boxes/@"]["status"], "未調査")

    def test_ledger_alone_then_tree_no_overwrite(self):
        path = self.save("facts", self.data)
        before = path.read_bytes()
        report = run(self.project)
        self.assertIn("F1", report["unused"])
        self.assertNotIn("R1", report["unused"])
        self.assertEqual(run_render_or_check(self.project, True, {"study"}, False), 0)
        init(self.project, TEMPLATES / "general.yaml", "架空の出荷調査", "2024-06-30", reuse_facts=True)
        self.assertEqual(before, path.read_bytes())
        self.assertTrue(inspect(self.project)[1]["questions"])
        with self.assertRaises(ValueError):
            init(self.project, TEMPLATES / "general.yaml", "架空の出荷調査", "2024-06-30", reuse_facts=True)

    def test_change_propagates_to_calculation_summary_story(self):
        self.populate()
        run(self.project, checkpoint=True)
        run(self.project, check=True)
        self.data["facts"][1]["source_check"] = "差替版を依頼者が確認"
        self.data["facts"][1]["verified_by"] = "依頼者"
        self.save("facts", self.data)
        with self.assertRaises(ValueError):
            run(self.project, check=True)
        report = run(self.project)
        self.assertEqual(report["changed"], ["F/F2"])
        self.assertTrue({"F/C1", "Q/boxes/@", "Q/@total", "B/B1"} <= set(report["affected"]))
        self.assertIn("差替版を依頼者が確認", markdown(report))
        self.assertNotIn("非掲載テスト値", markdown(report))

    def test_unlinked_correction_and_reorder(self):
        self.populate()
        run(self.project, checkpoint=True)
        self.story["beats"].insert(0, {"id": "B2", "core_message": "先に出荷数を示す。"})
        self.save("thesis", self.story)
        self.data["facts"][-1]["value"] = "別の見方"
        self.save("facts", self.data)
        report = run(self.project)
        self.assertEqual(set(report["changed"]), {"F/J1", "B/B1", "B/B2"})
        self.assertIn("J1", report["unused"])
        self.assertEqual(report["affected"], [])

        self.assertNotIn("B/B1", report["recheck"])

    def test_new_claim_reopens_questions_without_rewriting_evidence(self):
        self.populate()
        run(self.project, checkpoint=True)
        before = (self.ssot / "facts.yaml").read_bytes()
        self.story["beats"][0]["core_message"] = "既存顧客が主因かもしれない。"
        self.save("thesis", self.story)
        report = run(self.project)
        self.assertTrue({"Q/@total", "Q/boxes/@", "F/C1", "F/F2"} <= set(report["recheck"]["B/B1"]))
        self.assertEqual(report["affected"], [])
        self.assertIn("必要な問いと反証を再検討", markdown(report))
        run(self.project, checkpoint=True)
        self.q["question"] = "海外を除くと何箱か。"
        self.save("research_tree", self.tree)
        report = run(self.project)
        self.assertIn("F/C1", report["recheck"]["Q/boxes/@"])
        self.assertIn("B/B1", report["affected"])
        self.assertEqual(before, (self.ssot / "facts.yaml").read_bytes())

    def test_role_conflict_and_retraction(self):
        self.populate()
        self.q.update(
            answer="一部確認", conflict="範囲が違う", missing="比較期間", context=[], counter_refs=["F1"]
        )
        self.save("research_tree", self.tree)
        self.assertIn("範囲が違う", markdown(run(self.project)))
        self.story["beats"][0]["withdrawn_reason"] = "反証を確認したため"
        self.save("thesis", self.story)
        report = run(self.project, checkpoint=True)
        self.assertIn("反証を確認したため", markdown(report))
        self.assertEqual(report["withdrawn"], ["B1"])
        self.q.update(context=["F1"])
        self.save("research_tree", self.tree)
        with self.assertRaises(ValueError):
            run(self.project)

    def test_counterevidence_outside_the_display_selection(self):
        self.populate()
        self.q.update(answer="一部確認", counter_refs=["U1"], conflict="帳票間で差がある")
        self.save("research_tree", self.tree)
        report = run(self.project)
        self.assertEqual(report["questions"]["boxes/@"]["checked"], self.q["checked"])
        self.assertEqual(report["questions"]["boxes/@"]["counter_refs"], ["U1"])
        self.assertIn("U1", report["evidence"])
        self.assertNotIn("U1", report["items"])
        self.assertIn("帳票間で差がある", str(report["links"]["B1"]["review"]))

    def test_displayed_record_and_chart_are_not_proof(self):
        self.populate()
        self.q.update(refs=["F2"], answer="一部確認", missing="西倉庫の内訳")
        self.data["facts"][1]["visual"] = {
            "type": "bar",
            "combine": True,
            "refs": ["F2", "F3"],
            "labels": ["東", "西"],
            "headline": "東倉庫40箱、西倉庫60箱。",
        }
        self.save("facts", self.data)
        self.save("research_tree", self.tree)
        report = run(self.project, checkpoint=True)
        self.assertIn("F3", report["display_only"])
        self.assertIn("F3", report["unused"])
        self.data["facts"][2]["note"] = "出荷伝票の集計に限定"
        self.save("facts", self.data)
        self.assertIn("B/B1", run(self.project)["affected"])
        run(self.project, checkpoint=True)
        self.q["applicability"] = "東倉庫のみ"
        self.save("research_tree", self.tree)
        self.assertIn("B/B1", run(self.project)["affected"])

    def test_private_literals(self):
        self.populate()
        self.data["facts"][6].update(value="50億円", detail="非公開の別契約の内容")
        self.save("facts", self.data)
        for text in ("提示額は50億円である。", "原本（R1）", "非公開の別契約の内容を使った。"):
            self.story["beats"][0]["core_message"] = text
            self.save("thesis", self.story)
            with self.assertRaisesRegex(ValueError, "制限項目"):
                run(self.project)

    def test_failed_register_cannot_leave_stale_inputs(self):
        self.populate()
        command = [sys.executable, str(Path(__file__).with_name("research_register.py")), str(self.project)]
        subprocess.run(command, check=True, capture_output=True)
        self.data["facts"][0]["restricted"] = True
        self.save("facts", self.data)
        self.assertNotEqual(subprocess.run(command, check=False, capture_output=True).returncode, 0)
        for name in ("register.json", "source_map.json", "coverage.md"):
            self.assertFalse((self.project / "views" / name).exists())

    def test_cycle_and_dangling_questions(self):
        self.populate()
        for ref in ("@total", "missing"):
            self.tree["synthesis"][0]["question_refs"] = [ref]
            self.save("research_tree", self.tree)
            with self.assertRaises(ValueError):
                inspect(self.project)

    def test_restricted_evidence_invalidates_preview(self):
        self.populate()
        run(self.project)
        self.story["beats"][0]["counter_refs"] = ["R1"]
        self.save("thesis", self.story)
        with self.assertRaises(ValueError):
            run(self.project)
        self.assertFalse((self.project / "views/iteration.json").exists())
        self.assertFalse((self.project / "views/iteration.md").exists())

    def test_rehearsal_with_question_and_estimate(self):
        self.populate()
        self.story["meta"] = {"deck_title": "出荷", "audience": "社内", "decision_asked": "検証方法"}
        self.story["beats"][0].update(
            order=1,
            title="出荷",
            audience_question="理由は何か",
            status="draft_by_ai",
            speaker_cue="対象期間から話す",
            fact_refs=["C2"],
        )
        self.story["beats"].append(
            {"id": "obsolete", "core_message": "採用しない仮説", "withdrawn_reason": "撤回"}
        )
        self.save("thesis", self.story)
        self.assertTrue(any(i.code == "S1-06" for i in validate(study_fields(self.data), self.story)))
        self.assertEqual(run_render_or_check(self.project, True, {"pitch", "drill"}, False), 0)
        for filename in ["02_pitch_outline.md", "03_qa_drill.md"]:
            text = (self.project / "views" / filename).read_text()
            self.assertIn("合計は100箱", text)
            self.assertIn("実績の裏付けには使えない", text)
            self.assertNotIn("採用しない仮説", text)

    def test_outputs_are_versioned_separately(self):
        self.populate()
        run(self.project, checkpoint=True)
        path = self.project / "views/brief.html"
        path.write_text("説明の初稿")
        run(self.project, files=["views/brief.html"])
        run(self.project, check=True)
        path.write_text("見出しの差し替え")
        run(self.project, checkpoint=True)
        with self.assertRaisesRegex(ValueError, "点検済み"):
            run(self.project, check=True)
        path = self.project / "views/register.json"
        path.write_text(json.dumps({"title": "旧版"}))
        with self.assertRaisesRegex(ValueError, "調査結果"):
            run(self.project, files=["views/register.json"])

    def test_page_map_matches_layout_ids_and_edition(self):
        self.populate()
        report = run(self.project)
        iid = next(i for i, item in report["items"].items() if item.get("record_ids"))
        page = dict(report["items"][iid], ids=[iid], page=1)
        path = self.project / "views/book.json"
        path.write_text(json.dumps([page]))
        self.story["meta"] = {"page_map": "views/book.json"}
        self.story["beats"][0]["slide_refs"] = [iid]
        self.save("thesis", self.story)
        run(self.project, checkpoint=True)
        page["record_ids"] = ["wrong"]
        path.write_text(json.dumps([page]))
        with self.assertRaisesRegex(ValueError, "引用ページ"):
            run(self.project, check=True)
        self.story["beats"][0]["slide_refs"] = ["missing"]
        self.save("thesis", self.story)
        with self.assertRaisesRegex(ValueError, "引用ページ"):
            run(self.project, check=True)

    def test_check_rejects_changed_view(self):
        self.populate()
        run(self.project, checkpoint=True)
        (self.project / "views/iteration.md").write_text("別の版")
        with self.assertRaises(ValueError):
            run(self.project, check=True)
