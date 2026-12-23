---
trigger: always_on
---

# 設定の変更は依頼する

- このコンテナの中で直接書いてよい設定: プロジェクトの `.agents/skills/`・`.agents/rules/`・`.claude/skills/`・`.claude/settings.local.json`（MCP のオン・オフ）、依存パッケージの manifest と lockfile（`package.json`・`pyproject.toml` など）。
- 書かない設定: `.devcontainer/`、`.mcp.json`、`.agents/mcp_config.json`、hook、共通のスキル（`/etc/claude-code/` の下）。どれも読み取り専用でマウントされている。
- `sudo`・`apt`・`npm i -g`・`uv tool install` は実行しない。コンテナを作り直すと消え、何を入れたかの記録も残らない。
- 書かない設定を変えたいときは、`.agents/requests/config-<短い名前>.md` に依頼を書いて止める。書き方:

```
---
kind: mcp | skill | hook | package | network
---
何を: （サーバー名・パッケージ名・ドメインなど）
なぜ: （どの作業で必要か）
試したこと: （プロジェクトのスキルで上書きして試した、など）
```

- `kind: skill` で共通のスキルに取り込んでほしいときは、直した全文をプロジェクトの `.agents/skills/` か `.claude/skills/` に置き、その場所を書く。
- `kind: hook` は、目的・イベント（SessionStart など）・何をするかを書く。スクリプトはホストが書くかレビューする。
- 依頼は concierge が集め、ホストがユーザーの承認を得て適用する。
