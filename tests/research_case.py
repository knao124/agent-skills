"""実額、訂正前後、連結消去、上期、複数の目次を含む回帰用の架空データ。"""

import sys
from copy import deepcopy
from pathlib import Path

import yaml


def load(path):
    return yaml.safe_load(path.read_text())


def write(path, data):
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False))


def financial_case(skill, base):
    sys.path.insert(0, str(skill / "scripts"))
    from _fact_deck_pl import PL_LABELS
    from paginate import paginate

    a = load(base / "input.yaml")
    b = load(base / "output.yaml")
    e = a["data"]["evidence"]
    a["example"] = b["example"] = False
    e.update(analysis="企業分析", scope="つばめ通信の連結損益と事業構成")
    d = b["data"]
    pages = [p for p in d["pages"] if p["role"] != "目次"]
    e["sources"].extend(
        [
            dict(
                id="PL" + str(j),
                title="連結財務諸表",
                revision=f"第{j}版",
                locator="損益計算書",
                access="社内",
                quote="下記の金額は百万円単位。",
            )
            for j in (1, 2)
        ]
    )

    def branch(key, tree, title):
        return dict(
            id=key,
            tree=tree,
            label=title,
            parent_id=None,
            axis=tree,
            grain=tree + "全体",
            stop_when="明細と合計が一致する。",
            granularity_level=tree,
        )

    e["branches"].insert(0, branch("PL", "全社", "連結損益"))
    e["branches"].append(branch("Event", "個別事象", "訂正の経緯"))
    for j in range(3, 7):
        e["branches"].append(dict(e["branches"][1], id="B" + str(j), label="部門" + str(j)))
    facts = e["facts"]

    def record(subject, period, metric, n, rev=2):
        k = "A" + str(len(facts))
        facts.append(
            dict(
                id=k,
                subject=subject,
                period=period,
                metric=metric,
                definition=metric,
                number=n,
                unit="百万円",
                status="事実",
                source_ids=["PL" + str(rev)],
                verification="財務諸表の科目と期間を照合。",
                access="社内",
                value=f"{n}百万円",
                notes=[],
            )
        )
        return k

    periods = ["2023年通期", "2024年通期", "2025年通期"]
    rows = [[0, 0, 0, 2, -2], [100.05, 70, 30, 30, 0], [120, 65, 55, 32, 23]]
    series = [
        record("連結", year, m, n)
        for year, row in zip(periods, rows)
        for m, n in zip(PL_LABELS.values(), row)
    ]
    old = record("連結", periods[-1], "営業利益", 21, 1)
    facts[-2]["supersedes"] = old
    costs = [
        record("連結", "2025年上期", m, n)
        for m, n in [("費用合計", 50), ("売上原価", 30), ("人件費", 20), ("賃料", 0)]
    ]
    bridge = (
        [series[9]]
        + [
            record(s, "2025年通期", "営業利益前年差", n)
            for s, n in [("国内", 30), ("海外", -5), ("連結調整", -2)]
        ]
        + [series[14]]
    )
    parts = [
        record(s, periods[-1], "営業利益", n)
        for s, n in [("国内", 30), ("海外", -5), ("連結調整", -2)]
    ]
    d["consolidations"] = [dict(total=series[-1], segments=parts[:2], adjustment=parts[-1])]

    def body(title, kind, keys, message, **opts):
        q = "P" + str(len(e["questions"]))
        e["questions"].append(
            dict(
                e["questions"][0],
                id=q,
                branch_id="PL",
                question=title + "はどう変わったか。",
                label=title,
                refs=keys,
                period="2023年から2025年",
                purpose="利益の変化を確認する。",
                checked="財務諸表",
                answer=message,
                granularity_level="全社",
                caveats=[],
            )
        )
        pages.append(
            dict(
                title=title,
                message=message,
                bullets=[],
                caveats=[],
                role="事実",
                branch_id="PL",
                question_ids=[q],
                fact_ids=keys,
                visual=dict(type=kind, reason="同じ基準で比較する。", **opts),
            )
        )

    for j, title in enumerate(
        ("通期3期の実績", "2024年の前年差", "2025年の前年差", "実額と率の推移"), 1
    ):
        body(
            title,
            "通期PL",
            series,
            "連結営業利益は赤字から黒字に転じた。",
            panel=j,
            series=series,
            rounding_allowance=0.05,
        )
        pages[-1]["caveats"] = [
            "2024年の粗利に丸め差0.05百万円。2025年の営業利益は21百万円から23百万円に訂正。"
        ]
    body(
        "上期の費用構成", "上期費用構成", costs, "売上原価が上期費用の60％を占める。", series=costs
    )
    body(
        "部門別の利益増減",
        "部門利益増減",
        bridge,
        "国内部門の増益が海外部門の減益を上回る。",
        series=bridge,
    )
    body("連結調整", "表", parts, "部門計25百万円から2百万円を消去した。", series=parts)
    body("訂正前の開示", "文章", [old], "会社は営業利益を21百万円から23百万円に訂正した。")
    for j, key in enumerate(["PL"] * 8 + ["Event", "B3", "B4", "B5", "B6"]):
        ident = "Open" + str(j)
        label = "費用の明細" + str(j + 1)
        level = next(br["granularity_level"] for br in e["branches"] if br["id"] == key)
        q = dict(
            e["questions"][1],
            id=ident,
            label=label,
            question=label + "はどの取引に対応するか。",
            purpose="取引ごとの採算を確認する。",
            request="取引明細",
            checked="損益計算書の合計のみ。",
            period="2025年",
            branch_id=key,
            granularity_level=level,
            context=[],
        )
        e["questions"].append(q)
        d["gaps"].append(
            dict(
                question_id=ident,
                **{k: q[k] for k in ("question", "purpose", "period", "checked", "request")},
            )
        )
        pages.append(
            dict(
                pages[1],
                branch_id=key,
                question_ids=[ident],
                title=label,
                message=q["question"],
                bullets=[q["purpose"], q["checked"], q["request"]],
            )
        )
    e["reading_order"] = [
        q["id"] for br in e["branches"] for q in e["questions"] if q["branch_id"] == br["id"]
    ]
    d["pages"] = paginate(e, pages, {"B1": [2]})
    a["data"]["approved_pages"] = deepcopy(d["pages"])
    write(base / "input.yaml", a)
    write(base / "output.yaml", b)
    return a, b


if __name__ == "__main__":
    financial_case(Path(sys.argv[1]), Path(sys.argv[2]))
