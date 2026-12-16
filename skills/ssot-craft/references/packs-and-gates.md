# ドメインパック・オーバーレイと機械ゲート（v2.0）

## 1. 宣言的ドメインパックとオーバーレイ（`assets/packs/`）

調査設計（`mode: 設計`）では、テーマに応じたドメインパックと任意のオーバーレイを組み合わせて、N階層のロジックツリーと初期の問いを自動生成する。

### 組み込みドメインパック

| `domain_pack` | 対象テーマ | トップツリー構成 | 必須バックボーンスロット |
|---|---|---|---|
| `general` | 汎用調査（3ツリー骨格） | `対象全体像` / `構成要素・構造` / `動態・論点・例外` | `G0_SCOPE_MAP`, `G1_COMPONENTS`, `G2_MECHANISM_AND_LIMITS` |
| `corporate` | 企業分析（中立・事実ベース） | `全社` / `個別事業` / `個別事象`（厳格3本） | `C0_ENTITY_MAP`, `C1_SCOPE`, `C2_PORTFOLIO_PL`, `C3_PERF_CHANGE`, `C4_CASH_CONVERSION`, `C6_LIQUIDITY`, `C8_GOVERNANCE`, `E1_EVENTS_SCAN` |
| `book-synthesis` | 書籍・論文の論理統合 | `全体体系・入口定義` / `主張ロジック・仕組み` / `実例・反証・適用限界` | `BK0_ENTRY_TERMS`, `BK1_WHOLE_MAP`, `BK2_THESIS_TREE`, `BK3_CASES_AND_LIMITS` |
| `tech-architecture` | システム・技術構成監査 | `全体構成・境界` / `コンポーネント・データフロー` / `非機能・運用・障害リスク` | `TA0_CONTEXT_BOUNDARY`, `TA1_COMPONENTS`, `TA2_NFR_AND_FAILURE` |
| `market-industry` | 市場・産業構造分析 | `市場定義・規模` / `バリューチェーン・競争構造` / `規制・技術変化・論点` | `MI0_MARKET_DEF`, `MI1_VALUE_CHAIN`, `MI2_DRIVERS_AND_RISKS` |

### 組み込み事業モデルオーバーレイ（`assets/packs/overlays/bm/`）

| オーバーレイID | 対象モデル | 主な専門化・追加観点 |
|---|---|---|
| `bm/sms` | SMS配信 | 課金通数・用途構成・顧客増減・接続原価・認証代替・障害影響 |
| `bm/lease` | 設備賃貸 | 稼働率・賃料条件・運転費・機番権利担保・入金消込・満了回収 |
| `bm/projects` | 受託開発 | 請負/準委任構成・受注残検収・予定対実績工数・追加工数と引当 |
| `bm/saas` | SaaS・継続課金 | ARR/MRRブリッジ・NRR/GRR・課金単位/前受・インフラ原価・解約要因・CAC回収 |
| `bm/manufacturing` | 製造 | 商流需要家・支給材区分・数量照合・価格転嫁・歩留まり・専用部材在庫 |
| `bm/restaurant` | 店内飲食 | 施設依存・予約経路・既存店客数単価・食材差異・店別利益・席回転・衛生/賃借 |
| `bm/deli` | 惣菜販売 | 施設依存・物量収支と廃棄・定価対値引・工場/区画原価・精算差額・衛生/賃借 |

オーバーレイは `adds`（コンテナへの子枝追加、または葉枝への問い追記）、`specializes`（対象葉枝への専門化マージ。ハイブリッド枝を作らない）、`replaces`（置換し `scope_decisions` に `subsumed` を自動記録）、`removes`（保留し `scope_decisions` に `deferred` を自動記録）の4操作で合成する。非企業向けの参考オーバーレイとして `assets/packs/overlays/book/practical-guide.yaml` を同梱している。組み込みパック以外の独自パックを使う場合は `domain_pack: custom:<id>` 形式で明示する。

## 2. 構成エンティティと重要度区分（Materiality Tiers）と `entities.yaml`

`orientation.entities`（または `compose_design.py --entities entities.yaml`）に調査対象を構成する全主体（事業・法人・報告セグメント・章体系・サブシステム・プレイヤー等）を列挙し、各主体に重要度 `tier` と `tier_reason` を与える。

```yaml
entities:
  - id: SEG_MAIN
    name: 主力セグメント
    kind: segment            # segment / subsidiary / business / framework / module / player / component
    tier: core               # core / supporting / minor
    tier_reason: 主要報告区分
  - id: ENT_CORE
    name: 主力サービス
    kind: business
    parent_entity_id: SEG_MAIN
    segment: 主力セグメント
    tier: core
    tier_reason: 売上・利益の中核
    overlay: bm/saas         # 任意: 適用するオーバーレイIDまたは相対パス
```

- `core`：中核主体。コンテナ枝配下に観点別の葉枝（`corporate` では下限4問、汎用パックでは下限3問）と必要に応じたオーバーレイを展開する。
- `supporting`：準主力主体。単一問いの小枝乱立を防ぐため、エンティティ自体をコンパクトな葉枝（`corporate` では下限2問、汎用では下限2問）として展開し、オーバーレイは対応スロットへ直接マージする。
- `minor`：小規模・検証段階の主体。エンティティ自体を1〜2問の最小葉枝（`corporate`・汎用とも下限1問）として展開し、記載漏れを防ぎつつ無意味なページ膨張を抑える。
- `kind: segment` の親主体はグルーピング用のコンテナ枝として扱い、配下にアクティブな個別主体がある場合は親自体に下限問い数を課さない。`parent_entity_id` による多段セグメントにも対応する。

## 3. 設計レビューゲート（`outline.md`）

`scripts/compose_design.py` に `--outline outline.md` を渡して1ページのレビュー用アウトラインを生成し、実査に着手する前に次の5点を依頼者と確認する。

1. 構成エンティティに抜け漏れがないか（全法人・全事業・全主要モジュール等）。
2. `core` / `supporting` / `minor` の区分と理由が実態に合致しているか。
3. 親枝ごとの `split_type` / `split_axis` と L3 以降の `boundary_rule`（`unit` / `split_example` / `keep_example`）が明確か。
4. オーバーレイの収益式・専門化観点が対象に合っているか。
5. `scope_decisions` の保留・置換判断に妥当な理由があるか。

## 4. 機械検査ゲート（G1〜G7）

| ゲート | エラーコード | 検査内容 |
|---|---|---|
| **G1** 設計由来とバックボーン計上 | `DESIGN_REF`, `BACKBONE`, `PACK_UNKNOWN`, `TREE` | 入出力の `schema_version` 一致を強制（ダウングレード禁止）。v2.0 の `mode: 実査` で入出力の `design_ref` 一致を必須化し、`--check-files` で設計ファイル実体を読み込んで架空 `target_id` や無断脱落を検出。未知パック（`custom:` 以外）を拒否し、`mandatory_backbone_slots` の実計上（`disposition: active` での迂回不可）と `strict_trees` を全6スキル共通で検査。 |
| **G2** 全体地図とエンティティ下限 | `ENTITY_COV`, `FK`, `CYCLE` | v2.0 で `orientation` と `entities` 1件以上を必須化。`entities` の親子循環・矛盾参照（二重計上防止）を検査し、各エンティティが `tier_floors`（`corporate`: 4/2/1、汎用: 3/2/1）以上の問い数を持つか、`scope_decisions` で明示処分されていることを検査。 |
| **G3** 親主導の分割・ハイブリッド/プレースホルダ/空枝禁止 | `SPLIT`, `HYBRID_BRANCH`, `PLACEHOLDER`, `EMPTY_BRANCH`, `GRAIN` | v2.0 で子枝と直接問いの混在（ハイブリッド枝）および `is_container` 不整合を禁止。子枝を持つ親枝に `split_type` / `split_axis`（L3以降は `boundary_rule` も）を必須化。大小文字を問わずプレースホルダ分割軸・雛形 `stop_when` と空枝を拒否。 |
| **G4** 認識論的整合性 | `CONFLICT`, `SCOPE_DECISION`, `UNVERIFIED`, `FK` | `counter_refs` または `contradicts` 横断リンクがある問いは `coverage: 確認済` を禁止。`excluded` は訂正前でない `status: 事実` の `evidence_refs` を必須化。`pending_prereq` は自己参照および確認済みの前提問いを禁止。`subsumed` / `merged` の `subsumed_by` は実在IDへの参照整合を検査。 |
| **G5** 孤立事実の計上 | `ORPHAN_FACT` | v2.0 でどの問い・除外根拠・計算入力・訂正元からも辿れない事実に `unassigned_reason` を必須化し、逆に問いから直接参照されている事実への `unassigned_reason` 付与を禁止。 |
| **G6** 疑問の系譜ベース進化 | `GAP` | 持ち込まれた `gaps` は、(a) 原文一致・`refine_question` 記録、(b) 後継問いの `evolved_from` 参照＋対応する `tree_changes` 記録、(c) `target_kind: gap|question` の `scope_decisions` 処分のいずれかで系譜が追えることを検査。 |
| **G7** N階層ツリーと閲覧版の同型性 | `NAV`, `READING_ORDER`, `CROSS_LINK` | 全閲覧版で `branch_coverage()` による再帰集計（`矛盾あり` / `確認済` / `一部確認` / `未確認` / `未調査`）を統一し、コンテナ枝・`cross_links`・`reading_order` との整合を保つ。 |
