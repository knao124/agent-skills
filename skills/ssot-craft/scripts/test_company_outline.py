"""Regression cases for design before evidence selection."""

import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml
from company_scope import subjects, validate_plan
from research_register import design, load_yaml, TEMPLATES


class CompanyOutline(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        self.folder = self.project / "design"
        self.plan = dict(project="架空の仲介会社", as_of="2026-01-01",
                         company=["7.10"], segments=["仲介", "未整理部門"],
                         businesses=[dict(id="broker", title="仲介手数料", segments=["仲介"],
                                          include=["2.03","2.17"],
                                          rule="成約額と手数料率から収益を照合。預り金は別管理",
                                          focus="主な収益源")])
        self.args = self.project, TEMPLATES/"company-core.yaml", self.plan["project"], self.plan["as_of"]
        self.cmd = [sys.executable, str(Path(__file__).with_name("research_register.py")), str(self.project)]

    def save(self):
        (self.folder/"scope.yaml").write_text(yaml.safe_dump(self.plan, allow_unicode=True))

    def test_empty_lens_not_lost_and_partial_does_not_cover_parent(self):
        design(*self.args)
        self.save()
        cmd = self.cmd + ["--outline"]
        output = subprocess.check_output(cmd, text=True)
        self.assertFalse((self.project/"ssot").exists())
        self.assertIn("未整理部門 → 未対応", output)
        self.assertIn("未決の選択", output)
        self.assertIn("7.17", output.split("## 未決の選択")[1].split("## 報告区分")[0])
        self.assertIn("預り金", output)
        self.assertIn("7.07 営業・投資・財務", output)
        self.assertIn("7.14 利益の反復性", output)
        self.assertIn("採用なし", output.split("### B3")[1].split("### B4")[0])
        self.assertIn("broker/2.17", output)
        subprocess.check_output(self.cmd + ["--from-design"])
        self.assertEqual(output.rstrip(), (self.folder/"outline.md").read_text().rstrip())
        tree = load_yaml(self.project/"ssot/research_tree.yaml")
        self.plan["businesses"][0]["focus"] = "収益への影響が小さい"
        self.save()
        with self.assertRaisesRegex(ValueError, "不一致"):
            validate_plan(self.project, tree)

    def test_multiple_instances_and_cross_reference(self):
        design(*self.args, ["lease"])
        self.plan["businesses"] = [
            dict(id=k, title=k, model="lease", include=["lease-5","lease-6"]) for k in ["east","west"]]
        self.save()
        tree, _ = subjects(self.folder)
        for k in ["east","west"]:
            self.assertIn(k+"/lease-5",tree["outline"])
        self.assertIn("照合先　運転資本", tree["outline"])
        for section in tree["sections"][1:]:
            for item in section["branches"][0]["checks"]:
                self.assertTrue(item["request"].startswith(section["title"] + "について、"))
        self.plan["businesses"][0]["segments"] = ["存在しない部門"]
        self.save()
        with self.assertRaisesRegex(ValueError, "報告区分"):
            subjects(self.folder)

    def test_event_specific_unit_and_perspective_gaps(self):
        event = self.project/"events.yaml"
        event.write_text(yaml.safe_dump(dict(title="賃貸契約", branches=[
            dict(code="e1", group="設備の取得", title="引渡し", question="検収日はいつか。",
                 purpose="支払条件の充足確認", request="検収書", transaction=True,
                 targets=["C","east"], perspectives=["履行と検収"],
                 cross_checks=["7.10","6.03"], models=["lease"])])))
        design(*self.args, ["lease"], event)
        self.plan["businesses"] = [
            dict(id=k, title=k, model="lease", include=["lease-1"]) for k in ["east","west"]]
        self.save()
        tree, _ = subjects(self.folder)
        e = tree["sections"][-1]["branches"][0]
        self.assertEqual(set(e["links"]),{"east/6.03","C/7.10"})
        self.assertIn("lease-1", e["links"]["east/6.03"])
        self.assertIn("e1/east/6.03", tree["deferred"])
        self.assertIn("会計処理　未対応",tree["outline"])
        self.assertIn("履行と検収　E/e1",tree["outline"])
        p = self.folder/"events.yaml"
        data = load_yaml(p)
        for bad in [[], ["C"], ["east"], ["C", "absent"]]:
            data["branches"][0]["targets"] = bad
            p.write_text(yaml.safe_dump(data))
            with self.assertRaisesRegex(ValueError,"対象事業"):
                subjects(self.folder)

    def test_same_model_different_checks_and_late_event(self):
        design(*self.args, ["lease"])
        self.plan["company"] = ["7.10", "7.01"]
        self.plan["businesses"] = [
            dict(id="east", title="東", model="lease", include=["lease-5","2.20"]),
            dict(id="west", title="西", model="lease", include=["6.04"]),
        ]
        self.save()
        path = self.folder/"events.yaml"
        d = load_yaml(path)
        d["branches"] = [dict(code="e1", group="設備移転", title="移転", question="支払日はいつか。",
                            purpose="稼働中断と代金の照合", request="支払記録", transaction=True,
                            targets=["C","east","west"], perspectives=["決済と資金移動"],
                            cross_checks=["C/7.10","east/lease-5","west/6.04"])]
        path.write_text(yaml.safe_dump(d))
        tree, _ = subjects(self.folder)
        self.assertIn("east/2.20 採用、west/2.20 未採用", tree["outline"])
        self.assertEqual(tree["sections"][-1]["branches"][0]["links"],
                         {"C/7.10":"採用","east/lease-5":"採用","west/6.04":"採用"})
        for bad in ["6.04","west/2.999","west/7.10","unknown/6.04"]:
            d["branches"][0]["cross_checks"][-1] = bad
            path.write_text(yaml.safe_dump(d))
            with self.assertRaisesRegex(ValueError, "照合先"):
                subjects(self.folder)
        d["branches"][0]["cross_checks"][-1] = "west/6.04"
        path.write_text(yaml.safe_dump(d))
        subprocess.check_output(self.cmd + ["--from-design"])
        coverage = (self.project/"views/coverage.md").read_text()
        for detail in ["設備移転","決済と資金移動","west/6.04 採用","east/lease-5 採用"]:
            self.assertIn(detail, coverage)
        register = load_yaml(self.project/"ssot/research_tree.yaml")
        self.assertNotIn("outline", register)
        validate_plan(self.project, register)

    def test_inapplicable_lens_and_bad_segment_assignments(self):
        design(*self.args)
        self.plan["deferred"] = {"broker/B3":{"status":"見送り","reason":"範囲を契約先に限定"}}
        self.save()
        doc = subjects(self.folder)[0]["outline"]
        part = doc.split("### B3")[1].split("### B4")[0]
        self.assertIn("見送り",part)
        self.assertNotIn("代わりの問い",part)
        for bad in [None, ["仲介", "仲介"], "仲介"]:
            self.plan["businesses"][0]["segments"] = bad
            self.save()
            with self.assertRaisesRegex(ValueError, "報告区分"):
                subjects(self.folder)

    def test_unlisted_broker_profit_bridge_without_a_predefined_model(self):
        design(*self.args)
        self.plan["company"] = ["7.01", "7.03", "7.07", "7.14", "7.17", "5.07"]
        self.plan["businesses"][0]["include"] += ["4.11","2.18","2.20"]
        self.plan["additions"] = {
            "broker": [dict(id="commission", lens="B5", title="仲介料の計上",
                            question="返品後の成約額に手数料率を掛けると売上に戻るか。",
                            purpose="取扱総額と純額売上の差を確かめる。",
                            request="成約台帳、手数料契約、返品・返金明細")]
        }
        self.save()
        report = subjects(self.folder)[0]["outline"]
        self.assertIn("broker/2.20 採用", report.split("### C3")[1].split("### C4")[0])
        self.assertIn("C/7.07 採用", report.split("### C5")[1].split("### C6")[0])
        self.assertIn("broker/commission",report.split("### B5")[1].split("### B6")[0])
        for phrase in ["成約台帳", "取扱総額と純額売上", "顧客預り金", "固定費の増減", "競合の追随", "追加した設備"]:
            self.assertIn(phrase, report)

    def test_saved_outline_is_not_overwritten(self):
        design(*self.args)
        self.save()
        (self.folder/"outline.md").write_text("reviewed")
        result = subprocess.run(self.cmd+["--from-design"], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("設計案が既にあります",result.stderr)
        self.assertFalse((self.project/"ssot").exists())
        self.assertEqual((self.folder/"outline.md").read_text(), "reviewed")
