"""Write a reproducible, wholly fictional company study, including its source ledger."""

import argparse
from pathlib import Path

import yaml

from research_register import TEMPLATES, compile_register, load_yaml, publish


def example_company():
    sections = [
        {
            "code": "1",
            "title": "企業概要",
            "branches": [
                {
                    "code": "1.01",
                    "title": "拠点と業務範囲",
                    "review_note": "沿革と業務規程で拠点と担当範囲を確認した。",
                },
            ],
        },
        {
            "code": "2",
            "title": "事業と収益構造",
            "branches": [
                {
                    "code": "2.01",
                    "title": "梱包・出荷の取扱量",
                    "review_note": "拠点別の出荷数を年次合計と照合した。",
                },
                {
                    "code": "2.02",
                    "title": "当日出荷率",
                    "review_note": "締切時刻と対象期間を確認した。",
                },
                {
                    "code": "2.03",
                    "title": "顧客別の出荷量",
                    "gap_label": "既存顧客と新規顧客の出荷内訳",
                    "question": "2024年の新規顧客分は何万箱か。既存顧客分は2023年から何万箱増減したか。",
                    "purpose": "全社の出荷数が30万箱増えた背景を、新規契約と既存顧客の利用状況に分けて把握する。",
                    "checked": "年次集計には顧客番号がなく、契約開始年別の出荷数は分からない。",
                    "request": "2023年と2024年の顧客別出荷明細を契約開始日と照合する。取引が終了した顧客も含める。",
                },
            ],
        },
        {
            "code": "3",
            "title": "財務",
            "branches": [
                {
                    "code": "3.01",
                    "title": "通期損益",
                    "review_note": "3期の損益計算書で各期の利益を検算した。",
                    "pl": {"years": ["2022年", "2023年", "2024年"], "refs": []},
                },
            ],
        },
    ]
    sections[1]["branches"].insert(0,
        {
            "code": "2.00",
            "title": "全社の損益と事業別売上高",
            "review_note": "全社損益と外部売上高の内訳を照合した。",
        }
    )
    sections[2]["branches"][0]["pl"]["overview_branch"] = "2.00"
    sections[2]["branches"][0]["related"] = ["SEG-A", "SEG-B"]
    facts = []

    def add(key, branch, label, value, source, locator, **kw):
        facts.append(
            dict(
                id=key,
                slide_id="S-" + key,
                branch=branch,
                domain=branch[0],
                label=label,
                value=value,
                source=source,
                locator=locator,
                as_of="2024-12-31",
                updated_at="2025-03-31",
                source_check="架空の教材データ",
                detail=kw.pop("note", locator),
                note=kw.pop("caption", ""),
                epistemic=kw.pop("kind", "fact"),
                **kw,
            )
        )

    def combine(keys, kind, headline):
        facts[-len(keys)]["visual"] = {
            "type": kind,
            "refs": keys,
            "combine": True,
            "headline": headline,
        }

    for i, (date, event) in enumerate(
        [
            ("2018年", "東倉庫で通販商品の保管を開始した。"),
            ("2020年", "梱包と出荷の受託を始めた。"),
            ("2022年", "西倉庫を開設し、東西の2拠点で出荷を始めた。"),
        ]
    ):
        add(
            f"H{i}",
            "1.01",
            ["東西2拠点の開設経緯", "出荷業務の開始", "西倉庫の開設"][i],
            event,
            "架空の物流会社の事業報告書",
            "p.2 沿革",
            point_label=date,
        )
    combine(
        ["H0", "H1", "H2"],
        "timeline",
        "物流会社は2018年に保管業務を始め、2022年に出荷拠点を東西2か所に広げた。",
    )
    for i, (label, event) in enumerate(
        [
            ("通販事業者", "物流会社に注文データを送る。"),
            ("物流会社", "東西いずれかの倉庫で商品を梱包する。"),
            ("配送会社", "倉庫で荷物を受け取り、購入者に届ける。"),
        ]
    ):
        add(
            f"B{i}",
            "1.01",
            ["受注から配達までの役割分担", "梱包担当", "配達担当"][i],
            event,
            "業務委託契約書（架空）",
            "別紙1 業務分担",
            point_label=label,
        )
    combine(
        ["B0", "B1", "B2"],
        "flow",
        "物流会社が通販事業者の注文に応じて商品を梱包し、配送会社が購入者に届ける。",
    )
    for key, name, n in [("SEG-A", "保管", 560), ("SEG-B", "梱包・出荷", 840)]:
        add(
            key,
            "2.00",
            f"{name}事業の売上高",
            f"2024年の{name}事業の外部売上高は{n}百万円だった。",
            "年次報告書（架空）",
            "p.12 事業別売上高と料金体系",
            number=n,
            unit="百万円",
            point_label=name,
        )
    facts[-2]["basis"] = "保管スペースと保管日数に応じて課金"
    facts[-1]["basis"] = "出荷した箱数に応じて課金"
    combine(
        ["SEG-A", "SEG-B"],
        "bar",
        "2024年の売上高のうち、梱包・出荷は840百万円、保管は560百万円だった。",
    )
    facts[-2]["visual"]["total_ref"] = "P2-0"
    facts[-2]["label"] = "2024年の事業別売上高"
    for i, n in enumerate([86, 110, 140]):
        yr = f"{2022 + i}年"
        add(
            f"Y{i}",
            "2.01",
            ["年間出荷数の推移", "2023年出荷数", "2024年出荷数"][i],
            f"{yr}の出荷数は{n}万箱だった。",
            "出荷年報（架空）",
            "p.1 年間出荷数",
            number=n,
            unit="万箱",
            point_label=yr,
        )
    combine(
        ["Y0", "Y1", "Y2"],
        "line",
        "年間出荷数は2022年の86万箱から2024年の140万箱に増えた。",
    )
    for i, (name, n) in enumerate([("東倉庫", 84), ("西倉庫", 56)]):
        add(
            f"W{i}",
            "2.01",
            ["2024年の倉庫別出荷数", "西倉庫の出荷数"][i],
            f"2024年に{name}は{n}万箱を出荷した。",
            "出荷年報（架空）",
            "p.2 拠点別出荷数",
            number=n,
            unit="万箱",
            point_label=name,
        )
    combine(
        ["W0", "W1"], "bar", "2024年の出荷数は東倉庫が84万箱、西倉庫が56万箱だった。"
    )
    facts[-2]["visual"]["total_ref"] = "Y2"
    add(
        "T1",
        "2.02",
        "当日出荷率の定義",
        "両倉庫とも、営業日の正午までの注文を当日出荷率の集計対象とする。",
        "出荷管理規程（架空）",
        "第4条",
        caption="出荷日は配送会社に荷物を渡した日とする。土日と祝日は集計から除く。",
    )
    add(
        "U1",
        "2.02",
        "倉庫責任者が説明した当日出荷率",
        "東倉庫の責任者によると、2024年の当日出荷率は98%だった。",
        "東倉庫の責任者への聞き取り（架空）",
        "記録第3項",
        kind="unverified_claim",
        caption="受注時刻と引き渡し時刻の記録を入手しておらず、規程どおりに集計したか、対象が何件かは確認できていない。",
    )
    add(
        "Q1",
        "2.02",
        "東西の当日出荷率の差",
        "同じ集計条件で比べると、東西の倉庫で当日出荷率は何ポイント違うか。",
        "出荷管理規程（架空）",
        "第4条",
        kind="open_question",
        decision_impact="出荷が翌日以降にずれ込む割合を比べ、作業時間を詳しく調べる拠点を絞る。",
        checked="規程で締切時刻を確認した。東倉庫は責任者の説明のみで、西倉庫は集計値も未入手。",
        verification="2024年の受注記録と配送会社の集荷記録を注文番号で突き合わせ、各倉庫の当日出荷率を求める。",
    )
    pl = sections[-1]["branches"][0]["pl"]
    for j, values in enumerate(
        [
            [900, 600, 300, 210, 90],
            [1100, 810, 290, 220, 70],
            [1400, 980, 420, 280, 140],
        ]
    ):
        refs = []
        for i, (metric, value) in enumerate(
            zip(["売上高", "売上原価", "売上総利益", "販管費", "営業利益"], values)
        ):
            period = pl["years"][j]
            key = f"P{j}-{i}"
            add(
                key,
                "3.01",
                period + metric,
                f"{period}の{metric}は{value}百万円だった。",
                "年次報告書（架空）",
                "p.8",
                period=period,
                metric=metric,
                number=value,
                unit="百万円",
            )
            refs.append(key)
        pl["refs"].append(refs)
    return {"sections": sections}, {
        "meta": {
            "schema_version": 2,
            "project_name": "通販物流会社の企業調査（架空例）",
            "as_of": "2024-12-31",
            "epistemic_legend": load_yaml(TEMPLATES.parent / "facts.yaml")["meta"][
                "epistemic_legend"
            ],
        },
        "domains": [{"id": s["code"], "title": s["title"]} for s in sections],
        "facts": facts,
    }


def create(folder):
    tree, doc = example_company()
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "ssot").mkdir()
    for name, obj in [("research_tree", tree), ("facts", doc)]:
        (folder / "ssot" / (name + ".yaml")).write_text(
            yaml.safe_dump(obj, allow_unicode=True, sort_keys=False, width=140),
            encoding="utf-8",
        )
    publish(folder, *compile_register(tree, doc, folder))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    create(parser.parse_args().project)
