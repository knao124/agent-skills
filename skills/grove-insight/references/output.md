# 成果物の形式と生成手順

成果物は `report.md`(読者が単体で読む報告書)と `report.html`(同じ本文に、図、脚注の参照、付録のインタラクティブな要素を付けたもの)の 2 つを必ず作る。PDF は求められたときに HTML から作る。report.md の構成、番号と出典の扱い、文章の規範、執筆の工程は writing.md にある。この文書では成果物の一覧と形式、HTML の構成と生成スクリプトへの要件、レビュー、PDF について定める。

## 1. 成果物の一覧

| ファイル | 中身 | 作る工程 |
|---|---|---|
| `report.md` | 題、要約、本文の章、注、付録 A〜E(writing.md 1 節の型) | 執筆の工程 4.2〜4.5 |
| `synthesis/footnotes.json` | 脚注の実体(writing.md 2.2 節) | 4.2 |
| `figs/plan.md` | 図ごとの設計(図 n、ファイル名、本文の位置、何を示すか、見るべき 1 点、値の出所) | 4.2 |
| `figs/*.svg` | plan.md から描いた図。report.md と HTML の両方で使う | 5(HTML 担当) |
| `synthesis/build_html.py` | report.md と台帳から report.html、report_print.html、figs/*.svg を作るスクリプト | 5 |
| `report.html` | 単一ファイル。本文が先、付録が末尾 | 5 |
| `report_print.html`、`report.pdf` | 印刷用。求められたとき | 6 |

report.md の中の図は `![図 n. 説明](figs/xxx.svg)` で埋め込む。本文の「図 n」と plan.md の番号を一致させる。

## 2. report.html の仕様と作成

report.html は単一の HTML ファイルとし、外部の CDN を読み込まない(オフラインで開け、PDF 化でも崩れない)。図はインライン SVG で描き、動きは素の JavaScript で書く。データは `<script type="application/json">` で埋め込む。埋め込むデータの取得元は `grove.py export` の `tree_export.json`、`ledger/insights.json`、`ledger/frameworks.json`、`synthesis/footnotes.json`、`synthesis/outline.md` である。

### 2.1 構成

本文が先、付録が末尾である。画面を開いて最初に目に入るのは題と答えで、探索の規模ではない。

```
[題: 結論文]  [1 行: 調査日、対象期間、見通しの期間]
[要約: 問い / 答え / 手がかり 3〜5 本 / 見通しの表 / 次に見るもの / 読み方]
[本文: 第 1 章 … 第 k+3 章]   図はインライン SVG。脚注 [n] はホバーで注の文、クリックで付録 D の行へ
[注]                            footnotes.py が書いた一覧。各行から付録 D の行へリンク
---- ここから付録(既定で折りたたみ) ----
[付録 A 調査の方法とエージェントの動作]  規模のタイル(検索役、ノード、出典、事実、照合)、効いた入口、失敗と再実行
[付録 A-1 問いの木]      折りたたみの木、ノードの詳細(現行の TREE_HTML と同じ働き)
[付録 A-2 調査の流れ]    時間軸 × 深さの散布図(現行の flow_svg)
[付録 A-3 深い連鎖]      A → A' → A'' の例(現行の chains_svg)
[付録 A-4 論理の地図]    章・節 ⇔ 命題 ⇔ 事実。章・節の番号で引く
[付録 B 試算と実験の前提]
[付録 C 照合と訂正の記録]
[付録 D 注と事実の対応表]  注 / F id / 事実 / 出典 / URL / 照合。本文の [n] の飛び先
[付録 E 出典の表]          並べ替えと絞り込み(現行の SRC_HTML)
```

### 2.2 デザイン

- 白基調、アクセント 1 色(例: `#1f5fbf`)と、照合の状態を表す控えめな 3 色(確認、一部、未確認)。3 色は付録と脚注のホバーだけで使い、本文の文字には色を付けない
- 本文幅は 720〜880px とし、表と図は全幅まで広げてよい。スマホ幅(375px)で横スクロールが出ないようにする(広い表は表の中だけ横スクロールさせる)
- 見出しは 3 階層までとし、目次を左か上に固定する。目次は「要約 / 第 1 章 … / 覆しうるもの / 依頼の項目への答え / 付録」の 2 階層で、付録は 1 行にまとめ、開くと A〜E が出る
- 本文の見た目は report.md の見出しと段落をそのまま写す。本文に記号の凡例を置かない(凡例は付録 D と論理の地図の中に置く)

### 2.3 build_html.py への要件

HTML 担当はこのスクリプトをゼロから書く。満たすべき要件は次のとおりである。

入力と出力:

1. 入力は `report.md`(footnotes.py build の後)、`synthesis/footnotes.json`、`tree_export.json`、`ledger/insights.json`、`ledger/frameworks.json`、`synthesis/spine.md`、`synthesis/outline.md`、`figs/plan.md`、`synthesis/data/*.csv`(あれば)、`nodes/N*/experiment.md`(あれば)とする
2. 出力は `report.html`、`report_print.html`、`figs/*.svg` とする。標準ライブラリだけで動き、`python3 synthesis/build_html.py` で全部を作り直せる
3. 図の値は report.md、plan.md、台帳、data/ にあるものだけを使う。図ごとに使った値と出所を標準出力に print し、report.md の値との一致を検算する

本文:

4. report.md の `## 注` より前を本文として変換する。見出し、段落、表、箇条書き、コードブロック、太字、`[文](url)` のリンクを扱う。本文の文字列に F / S / I / C / N の番号があっても、リンクにしない(本文に番号が無いことは prose_check.py が保証する。HTML 側で番号を探して装飾する処理を本文に適用しない)
5. 脚注 `[n]`(`[1][3]` の連続を含む)を `<a class="fn" href="#note-n">` に変える。ホバーで注の文(footnotes.json の text と、footnotes.py が付けた照合の語)をツールチップに出す。クリックで付録 D の該当行(`id="note-n"`)へ飛び、行を一時的に強調する。Markdown のリンク `[文](url)` と取り違えない
6. `![図 n. 説明](figs/xxx.svg)` は、plan.md から描いた SVG をインラインで埋め込み、`<figure>` と `<figcaption>図 n. 説明</figcaption>` にする。同じファイルを 2 回埋め込まない(2 回目があれば警告を print する)
7. `## 注` の一覧は本文の末尾に置き、各行を付録 D の行へリンクする

付録:

8. `---` 以降の付録は `<details>` で包み、既定で閉じる。目次から付録の見出しに飛んだときは開く
9. 規模のタイル(検索役の本数、ノード、最大深さ、出典と一次の割合、事実、照合済みの件数、所要)は付録 A の冒頭に置く。本文と要約には置かない
10. 付録 A の中に、問いの木(折りたたみ、深さと kind の絞り込み、ノードの詳細)、調査の流れ(時刻 × 深さの散布図、節目の線、ホバーで問いを表示)、深い連鎖(A → A' → A'' の 3〜5 例)を置く。付録 A の文中の N id をクリックすると、問いの木の該当ノードが開くようにする
11. 論理の地図は章・節 ⇔ 命題(I)⇔ 事実(F)の対応を示す。章・節は outline.md の「担う主張:」で C と R を章に結びつけ、spine.md の C から支える F と反対の F を取る。表示は「1.2 買い手が、下げでも買い続ける層ではなくなった」のように章・節の番号と見出しで引き、C id は出さない。節をクリックすると、支える命題と事実、反対の事実が開く。命題の左線は closure、事実のチップは照合の状態で色分けし、凡例をこの節の中に置く。各事実から付録 D の行へリンクする
12. 付録 D の表(footnotes.py build が書いた FACTS ブロック)は、各行に `id="note-n"` を付け、F id と S id をクリックすると台帳の記述(claim、出典の題と URL、照合の状態)が出るようにする。並べ替えは注の番号順を既定にする
13. 付録 E の出典の表は、並べ替えと絞り込み(一次・二次、語)ができる。既定は本文で引いた出典だけで、「全件」で台帳の全出典を出す

印刷:

14. `report_print.html` は同じスクリプトから作る。付録を静的に展開し、問いの木は深さ 2 まで、論理の地図は全部開いた静的な形にして、付録 E には本文で引いた分だけを載せる。`beforeprint` で `<details>` を全部開く
15. 目次、操作のボタン、ツールチップは印刷時に表示しない

検査:

16. 作り終えたら、`<main>` の本文領域(付録の外)の可視テキストに含まれる 2.1 節の禁止語(番号、照合の語、仕組みの語)の数を print し、0 でなければ警告する
17. 375px と 1280px のスクリーンショットを撮れるように、外部フォントに依存しない(system-ui と Hiragino Sans、Noto Sans JP のフォールバック)

### 2.4 作成とレビューの手順

1. HTML 担当(Opus、背景。`role_backend` が `"codex"` なら `codex_role.py --as sonnet`)に、`report.md`、`synthesis/footnotes.json`、`figs/plan.md`、`tree_export.json`、`ledger/insights.json`、`ledger/frameworks.json`、`synthesis/spine.md`、`synthesis/outline.md`、この 2 節を渡す。`synthesis/build_html.py` を書かせ、そこから `report.html` と `figs/*.svg` を出させる
2. 中立レビュー(Sonnet、背景、HTML 担当とは別): ブラウザ相当の環境で開き(headless Chrome で 1280px と 375px のスクリーンショットを撮る)、次を点検して指摘を番号つきで返す
   - 冒頭: 最初の画面に題、1 行目、要約の問いと答えが入るか。規模の数字と番号の凡例が本文に出ていないか
   - 文章: 要約だけ読んで「要するに」を 5 行で書けるか。本文の 3 か所を無作為に選び、段落頭の文で話が追えるか、定義なしの語が無いか、数字に比較の相手があるか
   - 図: 値が report.md と一致するか。本文に「図 n」の言及があり、キャプションが体言止めか。同じ図が 2 回出ていないか
   - 脚注: ホバーで注の文が出るか、クリックで付録 D の行に飛ぶか、番号が初出順か
   - 付録: 既定で閉じているか、目次から飛ぶと開くか、論理の地図が章・節の番号で引けるか、問いの木の操作が動くか
   - 色の意味の説明があるか、375px で横スクロールが出ないか
3. 指摘を HTML 担当に直させる。反復は 2 回までとする。文章の指摘は執筆役に戻し、report.md を直してから HTML を作り直す(writing.md 5 節の 4.3 を回す)
4. 本体が最後に開いて確かめる(スクリーンショットを見る)
5. 成果物は SendUserFile で送る。SendUserFile が使えない環境では、`report.md` と `report.html`(作ったなら `report.pdf`)の絶対パスを返答に書く

## 3. PDF の生成手順

HTML に印刷用の CSS を足した `report_print.html` を作ってから PDF にする。

印刷用 CSS の要点は次のとおりである。

```css
@media print {
  @page { size: A4; margin: 14mm 12mm; }
  nav, .toc, .controls, .tooltip { display: none; }
  details { display: block; } details > * { display: block !important; }  /* 折りたたみを全部開く */
  .table-wrap { overflow: visible !important; }
  table.wide { font-size: 8.5px; }
  th { position: static !important; }  /* sticky を解除 */
  svg, figure, table, .card { break-inside: avoid; }
  h2 { break-before: page; }
}
```

インタラクティブな部分(問いの木、論理の地図)は、印刷時に全部を開いた静的な形で出るようにする(JS で `beforeprint` に全展開する)。

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --disable-gpu \
  --no-pdf-header-footer --print-to-pdf="$DIR/report.pdf" "file://$DIR/report_print.html"
```

作ったら、PDF のページを画像にして 3〜4 ページを目で確かめる(表の右端が切れていないか、図が割れていないか、脚注の番号が本文に残っているか)。

```bash
python3 scripts/pdf_pages.py "$DIR/report.pdf" "$DIR/pdf_check" 1 5 12   # 指定ページを PNG に
```
