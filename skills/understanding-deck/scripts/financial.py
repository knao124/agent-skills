"""PLの元表、連結調整、訂正履歴を事実IDで追跡する。"""

import re
from collections import defaultdict
from decimal import Decimal

from contract import check_fk, effective_pack, need

FINANCIAL_VISUAL_TYPES = frozenset({"通期PL", "上期費用構成", "部門利益増減"})


def should_verify_financials(evidence, data):
    return (
        effective_pack(evidence) == "corporate"
        or bool(data.get("consolidations"))
        or any(
            p.get("visual", {}).get("type") in FINANCIAL_VISUAL_TYPES
            for p in data.get("pages", [])
        )
    )


def amount(f):
    return Decimal(str(f["number"]))


def annual(visual, rows):
    from _fact_deck_pl import PL_LABELS, compute_pl_bundle

    need(len(rows) == 15 and len({f["subject"] for f in rows}) == 1, "PL", "3期×5科目")
    years = []
    values = []
    for i in range(0, 15, 5):
        period = rows[i : i + 5]
        year = period[0]["period"]
        need(
            all(f["period"] == year for f in period)
            and [f["metric"] for f in period] == list(PL_LABELS.values()),
            "PL",
            "期間・科目順",
        )
        need(
            all(f["definition"] == rows[j]["definition"] for j, f in enumerate(period)),
            "PL",
            "比較期間の定義",
        )
        years.append(year)
        values.append([f["number"] for f in period])
    need(
        len({re.sub(r"\d{4}", "", y) for y in years}) == 1
        and all(
            re.search(r"\d{4}", y) and not re.search(r"上期|下期|四半期|[1-4]Q", y) for y in years
        ),
        "PL",
        "比較期間",
    )
    data = dict(
        years=years,
        rows=values,
        unit=rows[0]["unit"],
        rounding_allowance=visual.get("rounding_allowance", 0),
    )
    try:
        compute_pl_bundle(**data)
    except ValueError as exc:
        raise ValueError(f"PL  {exc}") from exc
    return dict(data, page=visual["panel"])


def verify_financials(d, facts):
    packs = defaultdict(list)
    superseded = {f["supersedes"] for f in facts.values() if "supersedes" in f}
    for eq in d.get("consolidations", []):
        keys = [eq["total"], *eq["segments"], eq["adjustment"]]
        check_fk(keys, facts, "連結")
        rows = [facts[k] for k in keys]
        need(
            not superseded.intersection(keys)
            and len(keys) == len(set(keys))
            and all(f["status"] == "事実" for f in rows),
            "CONSOLIDATION",
            "重複または旧版",
        )
        need(
            len({(f["period"], f["metric"], f["unit"]) for f in rows}) == 1
            and amount(rows[0]) == sum(map(amount, rows[1:])),
            "CONSOLIDATION",
            "部門計と調整額が連結値に一致しません",
        )
    for p in d["pages"]:
        v = p["visual"]
        kind = v["type"]
        if kind not in ("通期PL", "部門利益増減", "上期費用構成"):
            continue
        ids = v.get("series", [])
        check_fk(ids, facts, kind)
        rows = [facts[k] for k in ids]
        need(
            len(rows) >= 3
            and len({f["unit"] for f in rows}) == 1
            and not superseded.intersection(ids)
            and all("number" in f and f["status"] == "事実" for f in rows),
            "PL",
            "数値・単位・訂正後の原典",
        )
        if kind == "通期PL":
            annual(v, rows)
            packs[tuple(ids), v.get("rounding_allowance", 0)].append(v["panel"])
        elif kind == "上期費用構成":
            need(
                len({(f["period"], f["subject"]) for f in rows}) == 1
                and "上期" in rows[0]["period"],
                "COST",
                "同じ上期を指定",
            )
            need(
                amount(rows[0]) > 0
                and min(map(amount, rows[1:])) >= 0
                and amount(rows[0]) == sum(map(amount, rows[1:])),
                "COST",
                "費用合計と内訳",
            )
        else:
            first, last = rows[0], rows[-1]
            need(
                first["subject"] == last["subject"]
                and first["metric"] == last["metric"]
                and first["period"] < last["period"]
                and re.sub(r"\d{4}", "", first["period"]) == re.sub(r"\d{4}", "", last["period"])
                and all(f["period"] == last["period"] for f in rows[1:-1]),
                "BRIDGE",
                "比較対象",
            )
            need(
                amount(first) + sum(map(amount, rows[1:-1])) == amount(last),
                "BRIDGE",
                "前期額と各増減が当期額に一致しません",
            )
    for panels in packs.values():
        need(panels == [1, 2, 3, 4], "PL", "通期の4枚を同じデータで順に指定")


def render(slide, v, rows):
    import _fact_deck_pl as pl
    import _fact_deck_primitives as prim
    from deck_lib import box

    if v["type"] == "通期PL":
        return pl.render_pl_visual(slide, annual(v, rows), 1.53)[1]
    values = list(map(amount, rows))
    unit = rows[0]["unit"]
    if v["type"] == "上期費用構成":
        total = values[0]
        x = prim.MARGIN_X
        box(slide, x, 1.8, 11, 0.5, f"{rows[0]['period']}　費用合計　{total:,}{unit}", 16, True)
        md = []
        for i, f in enumerate(rows[1:]):
            ratio = amount(f) / total
            width = prim.CONTENT_W * float(ratio)
            color = ("#14335C", "#2463AC", "#4689C6", "#8098B2", "#92BEE4", "#B1C2D4")[i % 6]
            if width:
                prim.add_rect(slide, x, 2.65, width, 0.78, fill_hex=color)
            x += width
            text = f"{f['metric']}　{amount(f):,}{unit}　{pl.fmt_actual_pct(ratio * 100)}"
            md.append("- " + text)
            y = 3.7 + i * 2.55 / (len(rows) - 1)
            prim.add_rect(slide, 0.58, y + 0.1, 0.18, 0.18, fill_hex=color)
            box(slide, 0.95, y, 11, 0.38, text, 14, True)
        return md
    # The two totals start at zero. Intermediate bars start at the previous balance.
    spans = []
    current = Decimal(0)
    for j, value in enumerate(values):
        start = Decimal(0) if j in (0, len(values) - 1) else current
        current = start + value
        spans.append((start, current))
    low = min(min(s) for s in spans)
    high = max(max(s) for s in spans)

    def y(v):
        return 5.67 - 3.45 * float((v - low) / (high - low or 1))

    step = prim.CONTENT_W / len(rows)
    prim.add_hline(slide, 0.55, y(0), prim.CONTENT_W)
    md = []
    for j, (f, (start, end)) in enumerate(zip(rows, spans)):
        x = 0.55 + step * j
        total = j in (0, len(rows) - 1)
        label = f["period"] if total else f["subject"]
        caption = pl.fmt_actual_num(values[j]) if total else pl.fmt_variance_num(values[j])
        color = prim.NAVY if total else prim.BLUE if end >= start else prim.AMBER
        if start != end:
            prim.add_rect(
                slide,
                x + step * 0.2,
                min(y(start), y(end)),
                step * 0.6,
                abs(y(start) - y(end)),
                fill_hex=color,
            )
        if j < len(rows) - 1:
            prim.add_hline(slide, x + step * 0.8, y(end), step * 0.4)
        box(
            slide,
            x,
            min(y(start), y(end)) - 0.38,
            step,
            0.33,
            caption,
            14,
            True,
            color,
            center=True,
        )
        box(slide, x, 5.86, step, 0.38, label, 12, True, center=True)
        md.append(f"- {label}　{caption}{unit}")
    box(slide, 0.55, 1.49, 5, 0.28, "単位　" + unit, 10)
    return md
