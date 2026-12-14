---
name: ssot-craft
description: Use this skill when iterating on a provisional storyline, logic tree or evidence ledger in any order, investigating a company or another complex topic, checking gaps and counterevidence, or preparing a study guide, briefing, investment argument or oral rehearsal. Reuse it for content changes discovered while making slides. Use pptx-craft for PowerPoint production and ssot-retro for reviewing past work sessions.
license: MIT
---

# 説明・問い・記録を行き来する

何から始めてもよい。手元にあるものから始め、依頼された成果物まで進める。仮の説明が調査の方向を決めても、その説明自体は根拠にならない。

| 今あるもの | まずすること | 他の二つをどう見直すか |
|---|---|---|
| ストーリーライン | 誰に何を伝えたいかを仮に書く。結論が粗くてもよい | 各主張が成立する条件と覆る条件を問いにする。既存の記録を探し、足りない証拠を特定する |
| ロジックツリー | 目的と対象を決め、親の問いに答えるための内訳をそろえる | 原資料と照らして足りない記録を集める。いまの問いで説明できない箇所を特定する |
| SSOT | 原資料の記載と留保を、個別に訂正できる単位で保存する | 既存の問いに答え、新しい論点なら枝を見直す。矛盾や別の説明が見つかれば、仮の主張を弱める、差し替える、撤回する |

[三つの入口と更新方法](references/iteration.md)に最小の例とコマンドを示す。案件の `ssot/thesis.yaml`、`ssot/research_tree.yaml`、`ssot/facts.yaml` は単独でも扱える。必要なものだけを作る。調査担当と設計担当は独立して進めてよい。未使用の記録も未回答の問いも残す。説明を頼まれていない調査で結論や投資判断を作らない。

## 入力から何を残すか

- 調査の設計は `research_tree.yaml` に残す。各問いの回答には根拠のID、留保、足りない情報を付ける。
- 原資料を照合した記録は `facts.yaml` に残す。どの資料に使うかは後から決められる。
- 誰に何をどの順で伝えるかは `thesis.yaml` に残す。説明の変更や撤回の理由もここに書く。
- これらを読み合わせた結果は `views/iteration.md` と `views/iteration.json` に出す。配布する資料は目的に合わせて生成する。訂正は元の入力に戻し、出力は再生成する。点検したファイルは `--record-files` で版を記録できる。

## 一巡するたびに確認すること

1. 主張ごとに「何が分かれば言えるか」「何が分かれば撤回するか」を決める。仮説に含まれない重要事象も原資料から探す。
2. 問いに記録を対応させ、判明した範囲と残る不足を答える。直接の根拠・参考・反証は問いごとに区別する。発言の存在、発言の内容、推計、実績を混ぜない。
3. 下位の回答を組み合わせて上位の問いに答える。要点から根拠をたどるとピラミッドになる。調査ツリーをまたいでよい。子の確認件数や口頭での納得から親の正しさを決めない。
4. `python3 scripts/iterate.py PROJECT` で変更の影響と未使用記録を調べる。新たな反証は参照の外からも探す。必要なら説明の筋そのものを改める。説明を変えたら、再び必要な問いと証拠を探す。
5. 今回の目的に対し、追加調査で答えや確度が変わり得る重要な点があれば続ける。入手できない場合は確認範囲、説明への影響、次に必要な資料を残す。各周で何を維持・変更・撤回したかを簡潔に伝える。

## 必要な手順を選ぶ

- 企業分析では[全社・個別事業・個別事象の設計](references/company-tree.md)を使う。企業共通と事業モデル別の候補から必要な問いを選び、初読で見つかった重要事象を別に追う。買い手分析は含めない。法人・事業・開示区分を期間別に照合する。
- 調査設計では[分岐の原則](references/research-principles.md)と[境界事例](references/research-cases.md)で、同じ親の下に並ぶ項目の軸と単位を点検する。[実査への展開](references/research-design.md)では企業用の `--outline` で試してから `--from-design` を使う。企業以外は[汎用例](assets/templates/research-trees/general.yaml)から始められる。
- 調査結果の検証では[問いごとの照合条件と旧台帳の再利用](references/coverage.md)を使う。対象・時期・範囲・単位・実績と予定・必要な内訳を先に決める。断定できない欄はそのまま残す。未入手、記載なし、不存在を区別する。
- 調査版の引き渡しでは[収集時点の保存・反証・独立レビュー](references/research-handoff.md)を行う。収集版の確定時に `research_register.py PROJECT --snapshot`、完成版で `--handoff --previous OLD/facts.yaml` を使う。新規で旧版がないときだけ比較元を省く。未実施、検査未通過、未照合の範囲は明示する。試作と完成版を分ける。
- 理解用メモ、会議用説明、暗記ドリルは[台帳・説明と出力の仕様](references/schema-and-views.md)を参照する。聞き手の疑問、決めたいこと、要点、取り上げない理由、想定反論を整理する。[口頭試問](references/dialogue-protocol.md)は本人が自分の言葉で説明する必要がある場合に行う。回答を1〜2問ずつ聞き、違和感は原典まで戻る。本人が確認するまで `owned_by_human` にしない。
- Web、文書、PowerPointは同じ回答と留保を使う。PowerPointの構成・描画・検査は `pptx-craft` に渡す。スライドの指摘が主張・問い・事実に及ぶときはここへ戻す。ページの移動だけで再調査しない。

新規案件に教材の数値を入れない。旧資料と旧台帳は保存し、使える根拠を引き継ぐ。制限情報と派生値は通常版の本文、図、索引、ノート、リンクから隔離する。作業用の記録をそのまま配布しない。

企業分析の型を変更するときは[独立評価](evals/company-analysis.md)を使う。再現例は[架空企業](scripts/fact_demo.py)を使い、実案件の内容を共通スキルに入れない。事後の改善は `ssot-retro` に戻す。
