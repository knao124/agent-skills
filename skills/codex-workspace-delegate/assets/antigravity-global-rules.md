# Antigravity Global Rules

## Google Drive / Gmail / Slack / Notion の参照・操作は Codex（`gpt-6.2-sol`）へ委譲する

- Google Drive、Gmail、Slack、Notion の検索・閲覧・下書き作成・アップロード・編集などの参照・操作が必要な場合は、自分でローカル CLI（`gog` や `gws` など）やブラウザを探索して詰まる前に、原則として T3 Code の `delegate_task` で Codex（`providerInstanceId: "codex"`, `model: "gpt-6.2-sol"`）へ委譲して進めること。
- Codex 側には Gmail・Google Drive・Slack・Notion のアプリコネクタ（`codex_apps.*`）が接続されており、複数社のアカウント（トライアイズ / Ridge Bull / GV など）の参照・書き込みを含めて扱える。
- 委譲時は次を必ず守ること。
  1. 同一スレッドで最初の `delegate_task` を呼ぶ前に `orchestrator_capabilities` を 1 回呼び、`codex` / `gpt-6.2-sol` が利用可能か確認する。
  2. 対象アカウント・会社・ワークスペース（例：`kobayashi@triis.co.jp`、`naoki.kobayashi@ridgebull.com` 等）をプロンプトに明記し、別会社のアカウントへ誤操作しないよう最初に接続先プロフィールを確認させる。
  3. 委譲プロンプトに「`codex_apps.*` ツールを呼ぶ際は、ツール定義・システムコンテキストにある非空の `link_id` 引数を必ず指定すること（`link_id` 省略エラーで諦めないこと）」を明記する。
  4. メール送信、Slack 投稿、ファイル削除などの取り消せない外部操作は、ユーザーが明示的に指示しない限り行わず、原則として参照・下書き作成・確認にとどめる。
  5. メール・Slack・Notion 等で確定済みの件名・本文を委譲先へ渡す際は、「本文案」などの曖昧な表現にせず「一字一句変更禁止（完全一致）」と明記し、言い換え・要約・語尾変更を禁止すること。
  6. 委譲プロンプトに秘密情報（トークン・パスワード等）を含めない。必要な本文は Codex 側で対象スレッドやドキュメントから直接読み取らせる。
  7. 完了後は結果（作成 ID・URL・格納ファイル一覧・引用や添付の欠落や重複の有無、および確定本文を渡した場合は読み戻した全文が一字一句完全一致していること）を検証してからユーザーへ報告する。
