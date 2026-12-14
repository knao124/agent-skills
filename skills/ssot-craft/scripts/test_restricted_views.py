"""Regression checks for restricted fields in pitch outlines and Q&A drills."""

import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from render_views import (
    load_yaml,
    render_pitch_outline,
    render_qa_drill,
    render_study_guide,
    run_render_or_check,
    validate,
)


class RestrictedViewsTest(unittest.TestCase):
    def setUp(self):
        folder = Path(__file__).resolve().parents[1] / "assets" / "templates"
        self.doc = load_yaml(folder / "facts.yaml")
        self.thesis = load_yaml(folder / "thesis.yaml")
        self.row = self.doc["facts"][0]
        self.row.update(restricted=True, value="銀行から10.00億円を借りた。")
        for beat in self.thesis["beats"]:
            beat["fact_refs"] = [k for k in beat["fact_refs"] if k != self.row["id"]]
        self.beat = self.thesis["beats"][0]

    def assert_blocked(self):
        self.assertTrue(
            any(
                i.severity == "FAIL" and i.code == "S1-14"
                for i in validate(self.doc, self.thesis)
            )
        )
        with self.assertRaises(ValueError):
            render_pitch_outline(self.doc, self.thesis, [])
        with self.assertRaises(ValueError):
            render_qa_drill(self.doc, self.thesis)

    def test_fact_and_slide_references(self):
        for version in [None, 1, 2, "2"]:
            if version is None:
                self.doc["meta"].pop("schema_version")
            else:
                self.doc["meta"]["schema_version"] = version
            for field, ref in [
                ("fact_refs", self.row["id"]),
                ("slide_refs", " " + self.row["slide_id"] + " "),
                ("slide_refs", self.row["id"]),
            ]:
                with self.subTest(version=version, field=field, ref=ref):
                    self.beat[field] = [ref]
                    self.assert_blocked()
                    self.beat[field] = []

    def test_unreferenced_private_values_stay_in_study_appendix(self):
        self.beat["slide_refs"] = ["S-01", self.doc["facts"][1]["slide_id"]]
        issues = validate(self.doc, self.thesis)
        self.assertFalse([i for i in issues if i.severity == "FAIL"])
        self.assertIn(self.row["value"], render_study_guide(self.doc))
        for output in (
            render_pitch_outline(self.doc, self.thesis, issues),
            render_qa_drill(self.doc, self.thesis),
        ):
            self.assertNotIn(self.row["value"], output)
            self.assertNotIn(self.row["id"], output)

    def test_public_derivation_is_blocked_with_or_without_schema_version(self):
        self.doc["facts"][1]["input_refs"] = [self.row["id"]]
        self.assert_blocked()
        self.doc["meta"].pop("schema_version")
        self.assert_blocked()

    def test_quoted_version_cannot_disable_validation(self):
        self.doc["meta"]["schema_version"] = "2"
        self.assertTrue(any(i.severity == "FAIL" for i in validate(self.doc, self.thesis)))
        self.beat["fact_refs"] = [self.row["id"]]
        with TemporaryDirectory() as tmp:
            project = Path(tmp)
            (project / "ssot").mkdir()
            for name, obj in (("facts", self.doc), ("thesis", self.thesis)):
                (project / "ssot" / f"{name}.yaml").write_text(
                    yaml.safe_dump(obj, allow_unicode=True), encoding="utf-8"
                )
            with redirect_stdout(StringIO()):
                result = run_render_or_check(project, True, {"pitch", "drill"}, False)
            self.assertEqual(result, 1)
            self.assertFalse((project / "views").exists())

    def test_restricted_flag_must_be_boolean(self):
        self.row["restricted"] = "false"
        self.assert_blocked()


if __name__ == "__main__":
    unittest.main()
