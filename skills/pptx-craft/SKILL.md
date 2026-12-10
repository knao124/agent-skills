---
name: pptx-craft
description: Use this skill when creating, revising, or reviewing PowerPoint (.pptx) decks, executive reports, investment-committee decks, proposals, or manuals. Enforces an outline-first text gate before slide generation, 1-main-message-per-slide logic, fact-vs-inference separation, automated PPTX linting (text density, AI-slop/draft remnants, color semantics, numeric signs/units, geometry/alignment, external honorifics), independent review, and PDF visual verification. Do not use for analyzing past feedback logs to extract new rules (use pptx-retro instead).
license: MIT
---

# pptx-craft: 再現性の高い PPTX 資料作成・品質ゲート

過去の資料レビューで反復した指摘を「工程ゲート」「機械検査（層 1）」「独立レビュー観点（層 2）」に組み込み、**初版から手戻りを最小化する**ための汎用 PPTX 作成スキル。

特定会社専用の章立て・テンプレート・用語規約（例：トライアイズの `investment-committee-report` 等）が別にある場合は、その規約を **会社固有の上書き層** として併用し、本スキルの汎用品質ゲート（段階合意・Lint・独立レビュー・PDF 確認）を必ず通す。

## 設計原則

1. **いきなり PPTX にしない（段階ゲート）**：スライドを描画する前に、上から順に読んで論理が通る「テキスト箇条書きの構成案」で合意を取る。
2. **合意下書きの無断改変禁止**：ユーザーが合意した箇条書き・文章から、スライド化時に勝手な省略や別表現への書き換えをしない（削る必要がある場合は事前に提案する）。
3. **1 メインメッセージ ＝ 1 スライド**：1 枚に別論点を押し込まない。タイトル／リード文と下部コンテンツ（表・図・補足）が 1:1 で裏付け合う構造にする。
4. **層 1（機械）と層 2（目視・論理）の分離**：機械で確実に検出できる欠陥は `scripts/pptx_lint.py` で事前に潰し、人の認知・論理・視覚品質は独立レビュー＋PDF レンダリング画像で検査する。

## ワークフロー（5 工程）

### Phase 1: テキスト構成案の合意（Outline Gate）

いきなり `.pptx` を生成しない（ユーザーが「構成案は不要で即 pptx 化」と明示した軽微修正時のみ省略可）。

1. **対象・目的・読者の確定**：社内意思決定か社外提案か（`--audience internal` / `external`）、読者が初見で前提知識を持つかを確認する。
2. **適用リファレンスの読み込み**：
   - 全資料共通：[references/rules-common.md](references/rules-common.md)
   - 意思決定・投資判断・提案系：[references/decision-deck.md](references/decision-deck.md)
   - 調査・技術・課題対策レポート系：[references/report.md](references/report.md)
   - 会社専用スキルが存在する場合はその規約・テンプレートも併読する。
3. **テキスト箇条書きの構成案を提示**：各スライドについて `スライド番号 / メインメッセージ（1 文） / サポート根拠・図表案 / 事実か推論かの区分` を、上から順に読むだけで全体が理解できる箇条書きで提示し、合意を得る。

### Phase 2: スライド生成（制作）

- 実行環境でマルチモデル委譲が使える場合は、**作成は上位モデル（例：Claude Opus 系）** に行わせ、司令塔が全体を統括する（ユーザーが別モデルを指定した場合はそちらに従う）。
- 合意済みの下書きテキストは省略・別表現に変えず忠実に反映する。
- **PDF 変換時のズレ防止**：
  - フォントは環境共通の書体（日本語は `Noto Sans JP` 等、テンプレート指定があればそれに準拠）に統一する。
  - テキストボックスはギリギリに詰めず、上下・左右に十分な余白を取り、自動伸縮や折り返しズレで他要素に被らない余白設計にする。

### Phase 3: 層 1 機械検査（`pptx_lint.py`）

生成した `.pptx` に同梱の Lint を必ず実行する。

```bash
python3 scripts/pptx_lint.py <deck.pptx> --audience internal   # 社内資料
python3 scripts/pptx_lint.py <deck.pptx> --audience external --external-names "〇〇株式会社,△△社"  # 社外提案
```

検査項目（詳細は `scripts/pptx_lint.py` 冒頭 docstring）：
- **FAIL（必ず修正してから次工程へ）**：ドラフト残骸・プレースホルダ（`TBD`、`原本確認要`、`パターンA`、`{...}` 等）、スライド外はみ出し、明確な要素重なり、PL 原価・費用行のマイナス記号（`▲`）不整合。
- **WARN（内容を見て対処または正当理由を確認）**：1 スライド文字過密、1 箇条書き／1 文の長すぎ、AI スロップ定型語・過剰比喩・不要前置き、色数過多・ポジティブ文脈の赤字、比率指標の金額換算欠落、近接要素の微小左ズレ、社外資料の敬称・敬語不足。

### Phase 4: PDF 変換 ＋ PNG レンダリング ＋ 層 2 独立レビュー

1. **PDF ＆ PNG 化**：LibreOffice（`soffice --headless --convert-to pdf` 等）で PDF を生成し、全スライドを PNG 画像化して **PDF 変換後の文字折り返し・ズレ・はみ出しを目視確認** する。
2. **独立レビュー（作成とは別コンテキスト／別モデル推奨）**：以下 6 観点を必ず点検し、不備を修正する。
   - **① 下書き忠実度**：合意したテキスト構成案からの無断省略・勝手な言い換えがないか。
   - **② 初見テスト**：主語・目的語が不明瞭な文、定義なしの独自造語・専門語、前段に根拠のない唐突な数字、後続スライドの概念を先に使う前方参照がないか。
   - **③ 1 メインメッセージ整合**：タイトル／リード文と下部コンテンツ（表・図・補足）が 1:1 で噛み合っているか、別論点が混入していないか。
   - **④ 事実と推論の分離**：現状の事実・課題と、将来の施策・試算・推論が混在していないか。
   - **⑤ 表・グラフ・図の一貫性**：表とグラフの数値・系列・単位・本部費用等の前提が一致しているか。矢印図の経路が途切れず閉じているか。
   - **⑥ トーン・視認性**：AI スロップっぽい大げさな表現がないか、最重要ポイントが太字等で際立っているか、社外資料の敬語が適切か。

### Phase 5: 納品

- 原則として **`.pptx` と `.pdf` の両方** を出力してユーザーへ提示する。
- 修正ラウンドを重ねた場合や、強いダメ出しを受けたスライドがある場合は、作業完了後または週次で `pptx-retro` を回し、指摘を抽象化してルール／Lint へ還元する。

## ローカル回帰テストとの連携

`~/.config/pptx-retro/bad-slide-cases/` に過去の失敗スライド（ローカル専用・非公開）が登録されている場合、ルールや `pptx_lint.py` を変更した際は過去ケースに対して再検査し、既知の失敗を検出できることを確認する。
