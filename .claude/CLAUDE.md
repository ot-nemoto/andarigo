# このリポジトリの開発ルール

## 開発手順

@WORKFLOW.md

## このプロジェクトの注意

- Python 3.12 の標準ライブラリだけで動く（`scripts/`・`tools/`）。毎日の実行を動かす Worker（`cloudflare/scheduler/`）は Node.js で、依存はない。
- PR を出す前に、CI（`.github/workflows/pages.yml`）と同じものを通す。

  ```bash
  ruff check .
  ruff format --check .
  python -m unittest discover -s tests
  (cd cloudflare/scheduler && npm test)
  ```

- Ruff の版は、`pages.yml` の `RUFF_VERSION` に合わせる。`tools/worldgen/` か `world/map.json` を直したときと、戦いの計算（`scripts/battle.py`）・戦法や大物や型の数値・目標の戦法の選び方を変えたときは、遅いテストも動かす（README の「テスト・リンター・フォーマッター」）。リリース PR では CI の `balance` が動かす。失敗したら、原因と案（直す・狙いを見直す・このまま出す）をユーザーに示し、決めてもらう。
- 作業ブランチは `develop` から切り、PR も `develop` に出す。`develop` へのマージで開発のサイトに、`master` へのリリース PR のマージで本番に公開される（`docs/SETUP.md`）。
- リリースの版は、取り込んだ PR の Label で決まる（`enhancement` があればマイナー、それ以外はリビジョンが上がる）。PR の Label を付け忘れない。
- 本番で確かめてから閉じたい Issue の PR は、`Closes` ではなく `Refs #番号` を書く（`docs/SETUP.md`）。今の配布したフックは `Closes` のない PR の作成を止めるので、この種の PR は Claude が作らず、ブランチを push するところまで行い、PR の作成を人に頼む。
- Dependabot の PR（GitHub Actions の更新）は、Issue がなくてよい。扱い方は `docs/SETUP.md` の「6. 外から使っているものの版を上げる」。
- ゲームの状態（`.state/`）はコミットしない（Cloudflare R2 に置いている）。
- `.claude/` の `WORKFLOW.md`・`settings.json`・`hooks/`・`skills/`・`RULES_VERSION` は、別のリポジトリ（開発の土台）から配布している。このリポジトリでは書き換えない。合わない点は、Issue に「## 土台に持ち帰る知識」として書き、ユーザーに伝える。
- この `CLAUDE.md` は、このリポジトリのもの。自由に書き換えてよい。
