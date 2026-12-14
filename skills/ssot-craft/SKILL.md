---
name: ssot-craft
description: Use this skill when structuring complex topics, M&A/investment evaluations, executive proposals, or strategy briefs by separating a comprehensive learning view (View 1) from a concise, decision-driven explanation view (View 2) backed by a two-layer Single Source of Truth (ssot/facts.yaml + ssot/thesis.yaml). Use for research trees, coverage gaps, and fact-only dossiers. Supports one claim per record, session coverage audits, recalculation from referenced inputs, automated View rendering and consistency checks (render_views.py), interactive closed-book oral-exam calibration (draft_by_ai, calibrating, owned_by_human) to deepen understanding and memorization, and first-principles auditing back to primary sources before handing off to slide creation (such as pptx-craft). Do not use for analyzing past ssot-craft sessions to evolve rules (use ssot-retro instead) or for final PowerPoint layout generation alone (use pptx-craft).
license: MIT
---

# ssot-craft: SSOT × 口頭試問による「理解・思考・暗記・説明資料」同時精緻化スキル

「自分が全体像を把握・学習するための資料（**View①：網羅・足し算**）」と「他人に説明して意思決定を得るための資料（**View②：引き算・自分の言葉で語れる＆暗記**）」を直列にコピペ・圧縮するのではなく、**2 層の正本（SSOT：`facts.yaml` ＋ `thesis.yaml`）から別々の View を自動生成し、口頭試問と第一原理監査を通じて自分の理解・暗記・資料精度を同時に高める**ための汎用スキル。

---

## 事実調査とロジックツリー

既存調査のやり直しでは、原資料と旧台帳を固定し、[旧台帳の照合手順](references/coverage.md#旧台帳をそのまま照合する)で根拠のある問いと検査が及ばない範囲を先に確認する。旧版と新版を別の出力先で比べ、旧記録の再利用と新しい確認結果を区別する。Web版にも register.json の evidence_audit を使い、条件未設定と条件一致を区別する。

先に問いごとの合格条件を決める。 何が分かれば答えられるか、似ていても答えにならない資料は何かを一つずつ挙げる。対象・期間・集計範囲・実績と予定を取り違えやすい問いや、複数の内訳を揃える問いには[固定条件と必要な内訳](references/coverage.md#固定条件と必要な内訳)を設計時に記す。資料を読む側は問いへの採否に関係なく、資料そのものが示す範囲を記録する。条件に合わない記録は台帳に残し、進捗から外す。

最初に[調査資料を渡す前の点検](references/research-handoff.md)を読み、旧台帳を保存する。収集担当はツリーへの割り当て前に `scripts/research_register.py PROJECT --snapshot` を実行する。設計担当は未採用の記録も含めて反証と調査漏れを点検する。Web版を含め、途中版を見せる前に自分で点検し、未実施の作業と未照合件数を明記する。

完成版を渡す前に、独立レビューの結果を記録し、`scripts/research_register.py PROJECT --handoff --previous OLD/facts.yaml` を実行する。旧台帳のない新規案件のみ --previous を省く。検査が通るまでは途中版とする。未回答の問いは残してよい。未採用の候補には理由を残し、原資料の重要事項から調査漏れを逆引きする。調査の充足度と設計の点検結果は別々に報告する。

調査ツリーを設計・改訂する前と、回答状況を判定する前に[調査の設計原則](references/research-principles.md)を読む。並列項目の区切り方を決め、[境界事例27件](references/research-cases.md)から該当する例を選んで試す。資料の未入手、記載なし、不存在の確認を区別する。[問いごとの判定記録](references/coverage.md#問いごとの判定記録)を残し、未採用の反証も確認してから資料に渡す。

[台帳の収集とツリーの設計](references/research-design.md#台帳の収集とツリーの設計を分担する)は別々に進められる。調査担当は分類が決まる前から出典付きで記録する。設計担当は問いを組み立て、調査で得た反例に応じて枝を見直す。資料ごとに research_tree.yaml の selection で採用IDを指定できる。未採用の記録も台帳に残す。調査の充足度は、対象の問いにどこまで答えられたかで測る。

企業調査ではまず[全社9観点・事業8観点と個別事象の設計](references/research-design.md#企業分析の観点を選ぶ)を使う。製造、店内飲食、惣菜販売、SMS配信、設備賃貸、受託開発のうち、対象の収益構造に合う問いを選ぶ。設計だけを先に確認するときは[全社・個別事業・個別事象を分ける手順](references/research-design.md#台帳を移す前に全社個別事業個別事象を分ける)を使う。既存台帳の項目から調査範囲を決めない。企業別の調査は[採用範囲の指定と --from-design](references/research-design.md#企業別に採用した問いを実査に移す)で始める。事業ごとにIDを付け、同一の収益モデルを複数の事業から参照できる。既存の型に収まらない事業や問いは[案件ごとに追加する](references/research-design.md#資料から見つかった問いを追加する)。

複数事業を持つ会社では[共通9分野と事業モデルの組み合わせ](references/research-design.md#共通の目次に複数の事業を重ねる)を使える。確認したい問いを checks に置き、参考情報だけで回答済みにしない。

調査設計、調査漏れの点検、事実と疑問を並べる資料には、[調査設計](references/research-design.md) と [網羅性の判定](references/coverage.md) を使う。初めに調査範囲を定義し、[企業分析](assets/templates/research-trees/company-analysis.yaml) または [汎用例](assets/templates/research-trees/general.yaml) を案件に合わせる。空の分類も確認の目的と必要資料を添えて残す。

この場合のPhase 1は `scripts/research_register.py` で事実台帳から確認用の目次と本文を作る。確認だけの段階では仮説、口頭試問、説明資料は不要。スライドは `pptx-craft` の事実確認用手順に引き渡す。

[架空の企業調査](scripts/fact_demo.py) で調査ツリーから資料まで試せる。企業分析では全社の規模を先に示し、事業と財務の両方から使う事実には主分類と関連参照を設定する。

## なぜこの進め方が必要か

- **情報の向きが逆**：View①（理解用）は「ファクト → 構造」のボトムアップ（足し算）。View②（説明用）は「聞き手に求める意思決定 → 最小限のファクト」のトップダウン（引き算）。View①をそのまま要約・整形すると主張がボケる。
- **「読んでわかる」と「口で語れる」は別回路**：AI が整えた資料を眺めるだけでは自分の頭を通らず、暗記もできず、集計ノイズやロジックの歪みも見抜けない。
- **SSOT 一元管理でズレを根絶**：一次資料から得た事実（`facts.yaml`）と、対話を通じて自分の言葉に落とした主張（`thesis.yaml`）を分離管理し、View①・View②・View③（暗記ドリル）を機械生成することで、更新漏れ・数値不整合・未検証事実の無自覚な断定を防ぐ。

---

## 全体構造（2 層 SSOT → 3 View）

```text
<project-dir>/
├── ssot/
│   ├── facts.yaml          # Fact層：事実・未検証情報・仮定・計算結果・判断・問い（ID・区分・出典・更新日）
│   └── thesis.yaml         # Thesis層：聞き手・意思決定・ビート骨格・30秒フック・引き算・成熟状態
├── views/                  # すべて render_views.py による自動生成（直接編集しない）
│   ├── 01_study_guide.md   # View①：理解用（facts.yaml を領域別に網羅展開＋要確認一覧）
│   ├── 02_pitch_outline.md # View②：説明用（thesis.yaml を骨格に引用Fact・整合チェック・進捗を展開）
│   └── 03_qa_drill.md      # View③：口頭試問・暗記ドリル（問題編と解答・返し編を分離）
└── README.md               # プロジェクト固有の運用メモ
```

詳細なスキーマ仕様・機械チェック一覧は [references/schema-and-views.md](references/schema-and-views.md) を参照する。

---

## 実行ワークフロー（4 フェーズ）

### Phase 0: 目的・聞き手・作業フォルダの確定

1. テーマ・対象案件名、View②の**想定聞き手**（例：経営会議、投資委員会、顧客役員）、**求める意思決定**（何を承認・合意してほしいか）を 1〜2 文で確定する。
2. SSOT を配置するプロジェクトディレクトリを確認する（既存フォルダに `ssot/` が無ければ同梱スクリプトで初期化する）。

```bash
python3 scripts/render_views.py init <project-dir> --title "<案件・テーマ名>"
```

### Phase 1: 一次資料からの Fact 整備 ＆ View①生成（足し算・ボトムアップ）

1. 一次資料（PDF、Excel、議事録、公式統計、コード・仕様書など）から事実を抽出し、`ssot/facts.yaml` に登録する。
   - `facts.yaml`の`value`と`thesis.yaml`の`core_message`では、最初の一文で市場の伸び縮みや案件判断への影響を伝える。通数が増えて単価が下がる場合は、金額で見た市場の増減を先に示す。根拠が足りなければ、何を判断できないかを書く。
   - 「上場同業」「〜倍で評価されている」といった略語や直訳を避け、「国内で上場する競合2社の企業価値は年間EBITDAの7〜9倍」と書く。株価の基準日、算出条件、比較から外した理由は`detail`か補足に移し、主文には判断に必要な意味を残す。
   - 登場主体が複数いる案件では、`facts.yaml`の`value`と`detail`に「誰が・誰に・何を」を明記する。メモのように主語を省かず、借入なら借り手と貸し手、相殺なら売掛先と対象の債務を書く。一次資料で確認できない当事者は未確認と記す。
   - 新規案件は `meta.schema_version: 2` を使う。一つだけ訂正・撤回できる主張ごとにIDを割り当てる。原文に二つの出来事があれば分割し、一つの計算に必要な入力はIDで結ぶ。事実の記述に評価を混ぜない。
   - 区分は事実 `fact`、未検証情報 `unverified_claim`、仮定 `assumption`、計算結果 `calculation`、判断 `judgment`、問い `open_question` のいずれか。AIの発言を一次資料の代わりに使わない。出典、該当ページ・節、基準日、入力IDと算式、確認方法と判断への影響は[仕様](references/schema-and-views.md)に従う。
   - 会話から作る場合は最初の発言まで遡り、補足・訂正、参照された別の会話と添付資料を確認する。発言の位置、主張ごとの対応ID、訂正先、対象外の理由、未照合の範囲を残す。重複や旧案を採用中の事実にしない。数値の一致、件数、類似検索だけで網羅済みとしない。
   - 移行では元台帳を保存し、旧IDから新IDへの対応表を作る。説明に必要な新IDだけを `fact_refs` に割り当て直す。原本がないものとアクセス制限を引き継ぐ。旧形式は読み取り可能で、`estimate` の一括変換は禁止。
   - 確認用スライドは1レコードにつき固有の `slide_id` を1つ使う。全件指定では台帳と出力のID集合と重複を検査する。制限情報は別冊か末尾に隔離する。説明用の集約は照合後に行う。
2. 想定聞き手の疑問の流れに沿って `ssot/thesis.yaml` に暫定ビート（目安 4〜8 ビート）を起票する。
   - `thesis.yaml`の`core_message`と`speaker_cue`にも「誰が・誰に・何を」を残す。複数の主体が登場するときは、口頭説明を短くしても各文の主語を省かない。
   - 初回はすべて `status: draft_by_ai` とし、各ビートに `audience_question`、`core_message`、`speaker_cue`、`fact_refs`、`what_we_cut`、`anticipated_pushback` を仮置きする。
3. レンダリング＆整合チェックを実行し、View①・View②・View③を生成する。

```bash
python3 scripts/render_views.py --project <project-dir>
```

- `S1-13`は`value`と`core_message`を文ごとに調べ、取引や判断の動作主を検出できないときにWARNを出す。該当するIDの正本を見直し、`detail`と`speaker_cue`も読み合わせる。
- **原則**：`views/` 配下のファイルは直接編集しない。修正は必ず `ssot/facts.yaml` または `ssot/thesis.yaml` に対して行い、`render_views.py` で再生成する。

### Phase 2: 口頭試問 ＆ 第一原理監査ループ（理解＋思考＋暗記＋SSOT強化）

いきなりスライド化せず、ビートごとに AI が**想定聞き手役**となって口頭試問を回す。詳細な進め方とチェック観点は [references/dialogue-protocol.md](references/dialogue-protocol.md) に従う。

1. **1〜2 問ずつ投げる（一気に全部聞かない）**：
   - ユーザーには **「資料を閉じた状態・雑な箇条書きや話し言葉のまま」** で答えてもらう。
   - 初回は「冒頭 30 秒の結論（Beat 1）」と「今の理解の棚卸し（自信がある所／詰まりそうな所）」から入るのが有効。
2. **ユーザーの言葉で `thesis.yaml` を上書きする（AI 仮置きを捨てる）**：
   - AI が無難に置いたフレーム（例：教科書的な定量指標推し）よりも、ユーザー自身の判断軸・優先順位・リアルな語彙を最優先で `core_message` と `speaker_cue` に反映する。
3. **記憶と SSOT のズレ・穴をピンポイント補正する**：
   - ユーザーの回答に対し、「合っている骨格」「本番で突っ込まれるズレ（1〜2 点）」「裏付けの穴（1 点）」を切り分け、覚えやすい丸め数字・暗記フック（`speaker_cue`）を添える。
4. **第一原理のツッコミが出たら、その場で止めて一次資料まで監査する**：
   - ユーザーから数値の違和感・基準のズレ・具体手段の疑問（「これ 2 倍づけのノイズでは？」「分析と施策で配賦基準が違わない？」「具体的にどうやって実現するの？」等）が出たら、**次のラウンドへ進まず一次資料や公的統計まで遡って検算・裏取り**する。
   - モデルや集計の歪みが見つかったら、言い訳せず **SSOT 自体（`facts.yaml` / `thesis.yaml`）を修正・拡充**し、`render_views.py` で両 View を即再生成する。
   - 現時点で裏付けが取れない事項は、無理に埋めず **`epistemic: open_question`（DD・確認事項）** として `facts.yaml` に明示的に残す。
5. **成熟状態を段階的に昇格させる**：
   - `draft_by_ai`（🤖 AI 仮置き）→ ユーザー回答を反映し数字・論理を突合中なら `calibrating`（🟡 突合中）→ ユーザーが腹落ちし自分の口で語れると確認できたら `owned_by_human`（✅ 確定済）へ昇格する。
   - **勝手に `owned_by_human` へ上げない**（必ずユーザーの腹落ち確認を経る）。

### Phase 3: リハーサル ＆ 成果物への接続（`pptx-craft` 等）

1. 全ビート（または対象ビート）が `owned_by_human` に到達したら、整合チェックを厳格モードで通す。

```bash
python3 scripts/render_views.py check --project <project-dir>
```

   - **FAIL（参照切れ・ID 重複・必須項目欠落等）が 0 件** であること。
   - **WARN（`unverified_claim` / `open_question` の引用、プレースホルダ残存等）** をすべて確認し、説明時の但し書き（例：「未検証・DD 確認要」）が `core_message` / `anticipated_pushback` に織り込まれていることを確認する。
2. 必要に応じ、`views/03_qa_drill.md` を使って資料を見ずに 3 分通し説明＆意地悪ツッコミのリハーサルを行う。
3. スライド（`.pptx`）へ展開する場合は、**`views/02_pitch_outline.md` と `ssot/facts.yaml` を `pptx-craft` の Phase ②（他人への説明フェーズ：構成案ゲート ②-2）へそのまま渡す**（非 PPTX 用途の会議メモ・口頭ブリーフは本スキル単体で完結させてよい）：
   - 各 Beat の `core_message` をスライドのメインメッセージの起点にする。
   - `pptx-craft` Phase ①で理解用 PPTX（集約説明 Synthesis スライド ＋ 事実・疑問 Atomic スライド群）を作成済みなら、ゼロから書き直さず、また理解用を単純圧縮せず、Beat の `fact_refs` / 任意の `slide_refs` に基づいて **Phase ①資産を ID 引用・組み替え・引き算** する。
   - `what_we_cut` に挙げた情報や View②未引用 Fact は本編へ戻さず、想定ツッコミ（`anticipated_pushback`）に備える最小限だけを Appendix へ配置する。
   - 図表選定（`chart-patterns.md`）・スライド生成・Lint・視覚監査・PDF 出力は `pptx-craft` の手順に従う。

---

## 厳守事項（ガードレール）

- **View①をそのまま説明用に圧縮しない**：View②は必ず `thesis.yaml`（聞き手の疑問と自分の判断）から組み立てる。
- **未検証情報を確定事実のように語らせない**：`unverified_claim` や `open_question` を View②で引用する場合は、`render_views.py` の警告に従い必ず留保・確認計画を添える。
- **出力のたびに `render_views.py` を回す**：`facts.yaml` / `thesis.yaml` を更新したら必ず再生成し、進捗（`X / N ビート確定済`）と整合チェック結果を最新に保つ。

---

## 事後・定期ループとの連携（`ssot-retro`）

- 案件・テーマが一区切りついた後や 2 週間ごとに **`ssot-retro`** を実行し、実践中の詰まり・口頭試問で効いた問い・第一原理で見抜いた新たな歪みパターンを脱色・抽象化して、本スキル（`SKILL.md` / `references/` / `scripts/render_views.py`）およびローカル改善台帳へ還元する。
