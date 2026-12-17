# agent-skills

`knao124` の Agent Skills 配布用 repository。

この repository は [Agent Skills specification](https://agentskills.io/specification) に従い、`gh skill` で preview / install / publish できる形で skill を管理する。

## Layout

`gh skill` が自動発見できる標準レイアウトに寄せる。

```text
skills/
  <skill-name>/
    SKILL.md
    evals/
      trigger-queries.json
      evals.json
    references/
    scripts/
    assets/
```

必須なのは `skills/<skill-name>/SKILL.md`。`evals/` はこの repository の運用ルールとして置く。

## Skills

| Skill | 内容 | Trigger |
| --- | --- | --- |
| `claude-worklog-summary` | Claude Code local transcript log から作業時間と会話圧縮メモを折りたたみMarkdownで出力する | Claude作業ログ、Agent作業ログ、会話圧縮メモ、PRコメント用の作業時間メモ、transcript log要約を頼まれたとき |
| `codex-consult` | Codex CLIを相談役として呼び、Codex同士で明示回数の設計相談・レビュー・反論を行う | Codex同士で相談、別Codexに聞く、2往復/3往復レビューなど、実装せずセカンドオピニオンを求めるとき |
| `codex-delegate` | 実装前にCodex同士で設計相談し、専用worktree上の実装役Codexへ作業委譲する | 実装役Codexに任せる、専用worktreeでCodexに実装させる、設計相談後に実装委譲するとき |
| `codex-worklog-summary` | Codex local rollout log から作業時間と会話圧縮メモを折りたたみMarkdownで出力する | Codex作業ログ、Agent作業ログ、会話圧縮メモ、PRコメント用の作業時間メモ、rollout log要約を頼まれたとき |
| `codex-workspace-delegate` | AntigravityやClaudeなどCodex以外のエージェントからGoogle Drive / Gmail / Slack / Notionを参照・操作するときに、T3 Codeの`delegate_task`でCodex（`gpt-6.2-sol`）へ委譲する | Google Drive・Gmail・Slack・Notionの検索、閲覧、下書き作成、アップロード、またはAntigravityグローバル憲章への委譲ルール設定を頼まれたとき |
| `daily-report` | GitHub PR、Slack投稿、Googleカレンダー予定を統合してSlack投稿用の日報を作る | 日報作成、Slack/PR/Calendar統合、日付別コードブロック、Slack投稿用の箇条書き日報を頼まれたとき |
| `daily-task-plan` | カレンダーとGitHubタスクからDocsの日報に一日の下書きを作り、記入した実績・メモをIssueとProjectへ反映する | 今日やること、日報への計画追記、日報からGitHubへの実績反映を頼まれたとき |
| `gh-pr-period-list` | `gh` で指定期間の自分のPRをopen/merge日時ベースで一覧化する | GitHub PRを指定期間で一覧化、merge日時を含める、open日時またはmerge日時で検索するよう頼まれたとき |
| `gh-pr-ja` | 日本語のPRタイトル・本文・diffコメントを作成、整理する | PR作成、PR本文の書き換え、レビューやインシデント文脈の追記、Files changed への日本語コメント追加を頼まれたとき |
| `git-worktree-start` | code change 前に clean な git worktree と `codex/` branch を用意する | 実装・修正・refactor・ドキュメント更新など、ファイル変更を伴う作業やそれをPR化する作業を始めるとき |
| `grove-insight` | 問いの木をAB-MCTS風の探索で深く伸ばし、集めた事実を抽象化・反証監査して一本の論とHTML/Markdown報告書に組み上げる | 木で深く調べて、洞察まで出して、理論的に、思索モードで、仮説を立てて検証まで、など深い洞察を伴うリサーチを頼まれたとき |
| `grove-search` | 答えの所在を逆算した複数探索ルートで並列検索と鮮度確認を回し、一次資料つきの表・一覧・最新動向を整理する | 深く調べて、ディープリサーチ、最新の〇〇を全部洗って、〇〇の値を対象ごとに集めて、と一次資料ベースの調査を頼まれたとき |
| `gws-calendar-agenda` | `gws` で指定期間の自分のGoogleカレンダー予定を取得し、日付・参加状態つきの表にまとめる | MCPなしでGoogleカレンダー予定を一覧化、参加状態つきで表にする、指定期間の予定をまとめるよう頼まれたとき |
| `gcloud-repo-config` | repo ごとの `gcloud` named configuration を安全に初期設定、検証、利用する | repo 固有の `gcloud` named configuration、`.codex/gcloud.local.toml`、`CLOUDSDK_ACTIVE_CONFIG_NAME`、service account impersonation の設定や利用を頼まれたとき |
| `issue-commander` | T3 Codeで親イシューの依存関係を整理し、役割ごとにモデルを割り当てて作業スレッドを調整する | 親イシューの司令塔、サブイシューの並行進行、担当スレッド間の引き継ぎや進捗確認を頼まれたとき |
| `meeting-minutes` | 会議録画・文字起こし・会議ツールURLから共有用の日本語議事録を作る | Notta/Zoom/Teams/Google Meet等の録画や文字起こしから、議事・決定内容・TODOつき議事録を頼まれたとき |
| `research-craft` | **親スキル（資料作成・調査の総合窓口）**。依頼内容に応じて配下5スキルを振り分け、複数成果物の版・担当・差し戻し・合意内容を管理する | 新しく資料を作りたい、調べて資料化したい、調査と資料作成を並行・複数相手に説明するとき（迷ったらまずこれ） |
| `ssot-craft` | 問いと原典を調査ツリーに整理し、事実台帳とローカルWebを作る | 一般調査、企業分析、訂正・反証の照合、未解決の問いの整理 |
| `understanding-deck` | 事実と疑問をツリー目次からたどれるPPTX、PDF、Markdownを作る | 調査結果の把握、PL比較、原資料の確認 |
| `storyline-craft` | 聞き手ごとに主張、反論、留保と撤回条件を整理する | 本人の考察の言語化、説明順の検討、口頭練習 |
| `explanation-deck` | 合意済みの原稿と図表を保ち、初見の聞き手向けのPPTXとPDFを作る | 会議での説明、報告、判断を求める提案 |
| `pptx-craft` | PowerPointの新規作成、部分修正、図表作成、PDF変換と品質検査を行う | 単発の作成や修正、体裁・文言の検査 |
| `pptx-retro` | Claude Code・Codex・Antigravity横断でPPTX作成時の指摘ログを抽出し、脱色・抽象化して汎用/会社専用ルールと改善台帳を更新する | 過去のスライド作成セッションの振り返り、ダメ出しのルール化・Lint化、改善台帳の更新を頼まれたとき |
| `publish-to-public` | ローカルHTMLを `knao124/public` に配置し、index/README導線更新、push、公開URL検証まで行う | HTMLを公開して、これを公開して、publicに公開、GitHub Pagesに載せて、と頼まれたとき |
| `reading-note` | 本やPDFを初見者の入口質問、ロジックツリー詳細、重要主張台帳、重要概念台帳、自己テスト、差分監査で精読代替ノート化する | 精読ノート、読書ノート、論理復元、本/PDFを深く理解したい、そもそも用語、ロジックツリー、登場概念・理解ゴール・本との差分監査を頼まれたとき |
| `requirements-doc-format` | 要件定義書の標準章立て、4観点、プロトタイプ/要件定義のフォルダ規約で作成・監査する | 要件定義書の作成・修正・監査、docs convention、v5フォーマット、001はprototyping/002は要件定義の明記を頼まれたとき |
| `skill-evolve` | 実データ3層ベンチマークと独立・読み取り専用の子セッション敵対評価でAgent Skillを自律反復進化させ、欠陥を機械ゲート・テストへ昇格してPASSまで仕上げる | スキルを自律ループで進化、独立レビューと複数案件ベンチマークでPASSまで磨く、汎化検証と機密スキャン付きでスキル改修を頼まれたとき |
| `slack-daily-report` | `agent-slack` で指定 workspace の自分の投稿を取得し、日報用の raw table と日時サマリを作る | Slack投稿から日報、作業時間つきの表、Slack/git/calendar統合前のrawデータ作成を頼まれたとき |
| `ssot-retro` | Claude Code・Codex・Antigravity横断で `ssot-craft` セッションの詰まりや第一原理監査の発見を抽出し、脱色・抽象化して汎用/会社専用ルールと改善台帳を更新する | 過去のSSOT×口頭試問セッションの振り返り、監査観点や `render_views.py` 検査のルール化、改善台帳の更新を頼まれたとき |
| `teamspirit-monthly-attendance` | ローカル設定を使い、TeamSpirit/Salesforce の月次勤怠時刻修正と工数割合登録を console script で厳密に支援する | TeamSpirit 勤怠表、勤怠時刻修正申請、承認申請、工数割合、Chrome/Console 自動化を頼まれたとき |
| `tweet-explainer` | X/Tweet URLをブラウザ優先、`~/.x-token` のApp-only token fallbackで読み、要約・解説する | X投稿やX ArticleのURLを読んで、要約・解説・HTML記事化を頼まれたとき |
| `video-explainer` | 動画URLやローカル動画/音声を取得・文字起こしし、詳細な解説記事へ変換する | 動画を見て、音声を文字起こし、トランスクリプト抽出、動画を記事化して、と頼まれたとき |
| `writing` | shokaiさんの文章の心得に沿って、解釈がぶれない日本語を書き、強調記号やカッコ書きを整理する | 日本語の説明、コードコメント、PR本文、ドキュメント、wikiを執筆・推敲・レビューするとき |

## Install

まず中身を確認する。

```sh
gh skill preview knao124/agent-skills claude-worklog-summary
gh skill preview knao124/agent-skills codex-consult
gh skill preview knao124/agent-skills codex-delegate
gh skill preview knao124/agent-skills codex-worklog-summary
gh skill preview knao124/agent-skills codex-workspace-delegate
gh skill preview knao124/agent-skills daily-report
gh skill preview knao124/agent-skills daily-task-plan
gh skill preview knao124/agent-skills gh-pr-period-list
gh skill preview knao124/agent-skills gh-pr-ja
gh skill preview knao124/agent-skills git-worktree-start
gh skill preview knao124/agent-skills grove-insight
gh skill preview knao124/agent-skills grove-search
gh skill preview knao124/agent-skills gws-calendar-agenda
gh skill preview knao124/agent-skills gcloud-repo-config
gh skill preview knao124/agent-skills issue-commander
gh skill preview knao124/agent-skills meeting-minutes
gh skill preview knao124/agent-skills pptx-craft
gh skill preview knao124/agent-skills pptx-retro
gh skill preview knao124/agent-skills publish-to-public
gh skill preview knao124/agent-skills reading-note
gh skill preview knao124/agent-skills requirements-doc-format
gh skill preview knao124/agent-skills skill-evolve
gh skill preview knao124/agent-skills slack-daily-report
gh skill preview knao124/agent-skills research-craft
gh skill preview knao124/agent-skills ssot-craft
gh skill preview knao124/agent-skills understanding-deck
gh skill preview knao124/agent-skills storyline-craft
gh skill preview knao124/agent-skills explanation-deck
gh skill preview knao124/agent-skills ssot-retro
gh skill preview knao124/agent-skills teamspirit-monthly-attendance
gh skill preview knao124/agent-skills tweet-explainer
gh skill preview knao124/agent-skills video-explainer
gh skill preview knao124/agent-skills writing
```

Codex の user scope に入れる例:

```sh
gh skill install knao124/agent-skills codex-consult --agent codex --scope user
gh skill install knao124/agent-skills codex-delegate --agent codex --scope user
gh skill install knao124/agent-skills codex-worklog-summary --agent codex --scope user
gh skill install knao124/agent-skills daily-report --agent codex --scope user
gh skill install knao124/agent-skills daily-task-plan --agent codex --scope user
gh skill install knao124/agent-skills gh-pr-period-list --agent codex --scope user
gh skill install knao124/agent-skills gh-pr-ja --agent codex --scope user
gh skill install knao124/agent-skills git-worktree-start --agent codex --scope user
gh skill install knao124/agent-skills grove-search --agent codex --scope user
gh skill install knao124/agent-skills gws-calendar-agenda --agent codex --scope user
gh skill install knao124/agent-skills gcloud-repo-config --agent codex --scope user
gh skill install knao124/agent-skills issue-commander --agent codex --scope user
gh skill install knao124/agent-skills meeting-minutes --agent codex --scope user
gh skill install knao124/agent-skills pptx-craft --agent codex --scope user
gh skill install knao124/agent-skills pptx-retro --agent codex --scope user
gh skill install knao124/agent-skills publish-to-public --agent codex --scope user
gh skill install knao124/agent-skills reading-note --agent codex --scope user
gh skill install knao124/agent-skills requirements-doc-format --agent codex --scope user
gh skill install knao124/agent-skills skill-evolve --agent codex --scope user
gh skill install knao124/agent-skills slack-daily-report --agent codex --scope user
gh skill install knao124/agent-skills research-craft --agent codex --scope user
gh skill install knao124/agent-skills ssot-craft --agent codex --scope user
gh skill install knao124/agent-skills understanding-deck --agent codex --scope user
gh skill install knao124/agent-skills storyline-craft --agent codex --scope user
gh skill install knao124/agent-skills explanation-deck --agent codex --scope user
gh skill install knao124/agent-skills ssot-retro --agent codex --scope user
gh skill install knao124/agent-skills teamspirit-monthly-attendance --agent codex --scope user
gh skill install knao124/agent-skills tweet-explainer --agent codex --scope user
gh skill install knao124/agent-skills video-explainer --agent codex --scope user
gh skill install knao124/agent-skills writing --agent codex --scope user
```

Claude Codeのuser scopeに入れる例

```sh
gh skill install knao124/agent-skills gh-pr-ja --agent claude-code --scope user
gh skill install knao124/agent-skills daily-task-plan --agent claude-code --scope user
gh skill install knao124/agent-skills claude-worklog-summary --agent claude-code --scope user
gh skill install knao124/agent-skills codex-workspace-delegate --agent claude-code --scope user
gh skill install knao124/agent-skills git-worktree-start --agent claude-code --scope user
gh skill install knao124/agent-skills grove-insight --agent claude-code --scope user
gh skill install knao124/agent-skills grove-search --agent claude-code --scope user
gh skill install knao124/agent-skills issue-commander --agent claude-code --scope user
gh skill install knao124/agent-skills pptx-craft --agent claude-code --scope user
gh skill install knao124/agent-skills pptx-retro --agent claude-code --scope user
gh skill install knao124/agent-skills research-craft --agent claude-code --scope user
gh skill install knao124/agent-skills ssot-craft --agent claude-code --scope user
gh skill install knao124/agent-skills understanding-deck --agent claude-code --scope user
gh skill install knao124/agent-skills storyline-craft --agent claude-code --scope user
gh skill install knao124/agent-skills explanation-deck --agent claude-code --scope user
gh skill install knao124/agent-skills skill-evolve --agent claude-code --scope user
gh skill install knao124/agent-skills ssot-retro --agent claude-code --scope user
```

チーム配布時は release tag に pin する。

```sh
gh skill install knao124/agent-skills gh-pr-ja --pin v0.1.0 --agent codex --scope user
```

### 日本語の文章ルール

`writing`は、shokaiさんの[文章を書く時の心得](https://github.com/shokai/agent-skills/blob/3a0ffd84d22faef73e42e96fedd3b54bbcfb4a66/plugins/kuden/skills/writing/SKILL.md)をMITライセンスで取り込んだもの。本文は原文を保ち、配布用のfrontmatterと評価例を添えている。著作権表示とライセンスは[skills/writing/LICENSE](skills/writing/LICENSE)に置く。

Codexで毎回適用する場合は、インストール後に`~/.codex/AGENTS.md`へ次を記載する。yomiyasuから切り替える場合は、毎回適用する指定と読み込み先を置き換える。両方を同時に適用しない。

```markdown
## 日本語の文章

- 日本語の回答、進捗報告、説明、作成する文章には、明示的な呼び出しがなくてもshokaiさんの`writing`を毎回適用すること。
- 会話開始時に `~/.codex/skills/writing/SKILL.md` を読むこと。読み込んだ後は、その会話の日本語出力を返す前に同じ基準で見直すこと。
- 文章の書き直しでは、主張、情報の比重、断定の強さ、文の働きを保ち、根拠のない情報を足さないこと。
- 通常の回答では推敲した本文だけを返すこと。「変えたところ」などの推敲報告は、ユーザーが文章の書き直しを依頼した場合に限ること。
- コード、コマンド、URL、識別子、原文どおりの引用、ユーザー指定の出力形式は、文章の推敲で変更しないこと。
```

`gh skill install`は既存のyomiyasuや`AGENTS.md`を自動で変更しない。元に戻す場合は、退避しておいたスキルと適用設定を復元する。

### 調査と説明、PowerPoint

迷ったらまず親スキル [research-craft](skills/research-craft/SKILL.md) から始める（依頼内容に応じて `ssot-craft` / `understanding-deck` / `storyline-craft` / `explanation-deck` / `pptx-craft` を自動で振り分け、複数成果物の版と受け渡しを管理する）。手元メモからの単発スライド作成・既存PPTX修正・検査だけなら [pptx-craft](skills/pptx-craft/SKILL.md) を直接使える。作業用YAMLはエージェントが作成する。

[要求と検証の対応表](tests/requirements.yaml)と[回帰テスト](tests/test_research.py)で、子の単独実行、版の受け渡し、PL、原文抜粋、納品物を確認できる。LibreOffice、Noto Sans JP、pdffontsを用意して次を実行する。

```sh
uv run --with pytest --with pyyaml --with jsonschema --with python-pptx --with 'pymupdf>=1.24,<2' --with fonttools python -m pytest -q -p no:cacheprovider tests
```

以下は旧版の解説資料。現在の手順は各スキルの説明を参照する。

- 解説スライド（PDF）：[docs/pptx-craft-two-phase-guide.pdf](docs/pptx-craft-two-phase-guide.pdf)
- 全頁対応テキスト（Markdown）：[docs/pptx-craft-two-phase-guide.md](docs/pptx-craft-two-phase-guide.md)

### Antigravity グローバルルール（Drive / Gmail / Slack / Notion の委譲）

Antigravity で全ワークスペース共通に Google Drive・Gmail・Slack・Notion の参照・操作を Codex（`gpt-6.2-sol`）へ委譲させる場合は、[skills/codex-workspace-delegate/assets/antigravity-global-rules.md](skills/codex-workspace-delegate/assets/antigravity-global-rules.md) の内容を `~/.gemini/config/GEMINI.md` へ配置する。T3 Code 経由の Antigravity を使う場合は、T3 側の Antigravity `config/GEMINI.md` からも同ファイルへシンボリックリンクを張る。

```sh
cp skills/codex-workspace-delegate/assets/antigravity-global-rules.md ~/.gemini/config/GEMINI.md
```

### grove-insight / grove-search

`grove-insight`と`grove-search`は、Holy Foxさんの[grove-deep-research](https://github.com/foxn2000/grove-deep-research/tree/c4763fd4bd393159e78324a87ae213f4003da4a0)をMITライセンスで取り込んだもの。著作権表示とライセンスは[skills/grove-insight/LICENSE](skills/grove-insight/LICENSE)と[skills/grove-search/LICENSE](skills/grove-search/LICENSE)に置く。

- `grove-insight`はClaude Code向けで、`~/.claude/skills/grove-insight`に配置される前提でスクリプトを呼び出す。`gh skill install knao124/agent-skills grove-insight --agent claude-code --scope user`で導入するとそのまま動作する。
- `grove-search`はClaude Code版とCodex版を1つのスキルに統合している。Claude Codeでは`references/worker-claude.md`、Codexでは`references/worker-codex.md`を参照する。
- 検索役の既定はログイン済みのCodex CLIのLunaで、利用できない場合はClaude Haikuへ切り替えられる。`grove-insight`ではPython 3と、PDF照合用にmacOSの`swift`を使う。
- `grove-insight`の執筆工程を最大限に使うには、文章規範スキル`yomiyasu`、`japanese-tech-writing-gen`、`cognitive-rhythm-writing`を別途`~/.claude/skills/`へ配置する。これら3本はこのrepositoryに含めない。

## Validate

ローカル検証:

```sh
# Python 3.11+
python3 -m pip install skills-ref
scripts/validate-skills.sh
```

`scripts/validate-skills.sh` は次を確認する。

- `skills-ref` による Agent Skills specification validation
- `evals/trigger-queries.json` と `evals/evals.json` の JSON shape
- `gh skill publish --dry-run` による `gh skill` discovery / publish validation

CI でも pull request と `main` push のたびに同じ検証を実行する。

## Publish

公開前に dry-run する。

```sh
gh skill publish --dry-run
```

release tag を作って公開する。

```sh
gh skill publish --tag v0.1.0
```

公開前に GitHub repository 側で次を有効化しておく。

- `v*` tag protection ruleset
- secret scanning
- code scanning
- release / tag の運用ルール

## Add Skills

新しい skill を追加するときは [CONTRIBUTING.md](CONTRIBUTING.md) を見る。
