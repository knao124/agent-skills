"""PLの計算、表とグラフの表示、編集可能な図形の座標を照合する。"""

import unittest
from decimal import Decimal

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.util import Inches

import _fact_deck_pl as pl

YEARS = ["2021年", "2022年", "2023年"]
ROWS = [[900, 600, 300, 210, 90], [1100, 810, 290, 220, 70], [1400, 980, 420, 280, 140]]


def slide():
    prs = Presentation()
    prs.slide_width = Inches(pl.prim.SLIDE_W)
    prs.slide_height = Inches(pl.prim.SLIDE_H)
    return prs.slides.add_slide(prs.slide_layouts[6])


def texts(page):
    return [s.text for s in page.shapes if s.has_text_frame and s.text]


def bars(page):
    return [s for s in page.shapes if s.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE]


class PLTest(unittest.TestCase):
    def test_summary_table_last_column(self):
        page = slide()
        _, md = pl.render_pl_visual(
            page, {"page": 1, "years": YEARS, "rows": ROWS}, 1.62
        )
        table = next(s.table for s in page.shapes if s.has_table)
        self.assertEqual(len(table.columns), 5)
        self.assertEqual(table.cell(8, 4).text, "+70.0")
        self.assertEqual(table.cell(9, 4).text, "+3.6pt")
        for i in range(1, len(table.rows)):
            self.assertIn(table.cell(i, 4).text + " |", md[i + 3])

    def test_zero_revenue_gap(self):
        rows = [[100, 120, -20, 20, -40], [0, 0, 0, 10, -10], [150, 90, 60, 50, 10]]
        b = pl.compute_pl_bundle(YEARS, rows, "百万円")
        self.assertEqual(b["m3"]["op"]["sratios"], ["△40.0%", "—", "6.7%"])
        self.assertEqual(b["s_rev_yoy_1"], "−100.0%")
        self.assertIsNone(b["rev_yoy_2"])
        self.assertIsNone(b["pl_12"]["gp"]["pt_dec"])
        page = slide()
        pl.render_pl_page4(page, b, 1.67)
        self.assertEqual(texts(page).count("算出不可"), 4)
        # No line may join two nonadjacent years across an undefined middle period.
        diagonals = [
            s
            for s in page.shapes
            if s.shape_type == MSO_SHAPE_TYPE.LINE and s.height and s.width
        ]
        self.assertFalse(diagonals)

    def test_reject_bad_inputs(self):
        for row in (
            [100, 80, 20, 10, 11],
            [100, 80, 19, 10, 9],
            [float("nan"), 0, 0, 0, 0],
            [-1, 0, -1, 0, -1],
        ):
            with self.subTest(row=row), self.assertRaises(ValueError):
                pl.compute_pl_bundle(YEARS, [row] * 3, "円")
        with self.assertRaises(ValueError):
            pl.compute_pl_bundle(["a", "b", "a"], ROWS, "円")

    def test_declared_rounding_retains_reported_amounts(self):
        rows = [[100, 70, 29.999, 10, 19.999]] * 3
        for allowance in [0, 0.0001, -1, True, 2]:
            with self.assertRaises(ValueError):
                pl.compute_pl_bundle(
                    YEARS, rows, "百万円", rounding_allowance=allowance
                )
        bundle = pl.compute_pl_bundle(YEARS, rows, "百万円", rounding_allowance=0.001)
        self.assertEqual(bundle["m3"]["gp"]["vals"][0], Decimal("29.999"))
        self.assertEqual(bundle["m3"]["op"]["vals"][0], Decimal("19.999"))
        pl.render_pl_visual(
            slide(),
            {"years": YEARS, "rows": rows, "page": 1, "rounding_allowance": 0.001},
            1.65,
        )

    def test_year_order_and_gaps(self):
        for years in [YEARS[::-1], ["2021年", "2022年", "2024年（訂正前）"]]:
            with self.assertRaises(ValueError):
                pl.compute_pl_bundle(years, ROWS, "円")

    def test_actual_loss_vs_signed_change(self):
        b = pl.compute_pl_bundle(
            YEARS,
            [[100, 80, 20, 60, -40], [100, 80, 20, 30, -10], [100, 80, 20, 70, -50]],
            "円",
        )
        self.assertEqual(b["pl_01"]["op"]["s_curr"], "△10.0")
        self.assertEqual(b["pl_01"]["op"]["s_diff"], "+30.0")
        self.assertEqual(b["pl_12"]["op"]["s_diff"], "−40.0")
        self.assertEqual(b["pl_12"]["op"]["s_pt_unit"], "−40.0pt")

    def test_shared_scale_both_directions(self):
        b = pl.compute_pl_bundle(YEARS, ROWS, "円")
        for k in ("shared_amt_axis", "shared_pt_axis"):
            axis = b[k]
            self.assertEqual(axis.mode, "mixed")
            self.assertIn(0, axis.ticks)
            self.assertAlmostEqual(
                axis.x_zero - axis.plot_left, axis.neg_axis_max * axis.px_per_unit
            )
            self.assertAlmostEqual(
                axis.plot_right - axis.x_zero, axis.pos_axis_max * axis.px_per_unit
            )
        a = b["shared_amt_axis"]
        for x in (-20, 70, 0):
            page = slide()
            pl._draw_signed_bar_and_label(
                page, a, x, x == 0, str(x), 2, 0.5, 0.2, 10, "op"
            )
            if not x:
                self.assertFalse(bars(page))
                continue
            (rect,) = bars(page)
            self.assertAlmostEqual(
                rect.width / Inches(1), abs(x) * a.px_per_unit, places=5
            )
            origin = rect.left if x > 0 else rect.left + rect.width
            self.assertAlmostEqual(origin / Inches(1), a.x_zero, places=5)

    def test_zero_change_both_axes(self):
        b = pl.compute_pl_bundle(YEARS, [ROWS[0]] * 3, "円")
        self.assertEqual(b["shared_amt_axis"].mode, "all_zero")
        self.assertEqual(b["shared_pt_axis"].mode, "all_zero")
        self.assertEqual(b["pl_01"]["op"]["s_pt_unit"], "0.0pt")

    def test_subdecimal_nonzero_signs(self):
        self.assertEqual(pl.fmt_variance_num(Decimal("-0.001")), "−0.001")
        self.assertEqual(pl.fmt_actual_pct(Decimal("-0.001")), "△0.001%")
        self.assertEqual(pl.fmt_variance_pt(Decimal("0.002"), True), "+0.002pt")
        self.assertEqual(pl.fmt_tick(0.025), "+0.025")

    def test_horizontal_signed_bar_geometry(self):
        page = slide()
        values = [4, -2, 0, 0, 0, 0, 0]
        pl.render_bar_chart(
            page, 0.55, 1.65, 7.85, 4.71, "増減", list("ABCDEFG"), values, "個"
        )
        pos, neg = bars(page)
        self.assertAlmostEqual(pos.width / neg.width, 2.0, places=5)
        self.assertLessEqual(abs(pos.left - neg.left - neg.width), 2)
        self.assertEqual(texts(page).count("0"), 5)

    def test_distinct_small_ticks(self):
        low, high, ticks = pl._nice_axis_ticks(-0.00000011, 0.00000017)
        self.assertLessEqual(low, -0.00000011)
        self.assertGreaterEqual(high, 0.00000017)
        self.assertIn(0, ticks)
        self.assertEqual(len(set(map(pl.fmt_generic_val, ticks))), len(ticks))
        for draw in (pl.render_bar_chart, pl.render_line_chart):
            page = slide()
            md = draw(
                page,
                0.55,
                1.65,
                7.85,
                4.71,
                "実績",
                ["甲", "乙"],
                [0.001, -0.0002],
                "円",
            )
            for v in ("0.001", "−0.0002"):
                self.assertIn(v, texts(page))
                self.assertIn(v, str(md))

    def test_reject_unreadable_series(self):
        for draw in (pl.render_bar_chart, pl.render_line_chart):
            for labels, values in [
                (["A"], [10]),
                (["A", "B"], [0, float("inf")]),
                (["X" * 300, "Y"], [1, 2]),
                (["", "Y"], [1, 2]),
            ]:
                with (
                    self.subTest(draw=draw, labels=labels),
                    self.assertRaises(ValueError),
                ):
                    draw(slide(), 0.55, 1.65, 7.85, 4.71, "実績", labels, values, "個")


if __name__ == "__main__":
    unittest.main()
