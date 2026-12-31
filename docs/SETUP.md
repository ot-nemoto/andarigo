# セットアップ手順

## 1. もののふの冒険（テキスト RPG）

1. もののふは名簿（`world/roster.json`）に書く（README の「もののふを投入する（名簿）」）。develop にマージすると開発のゲームに、リリースで master に入れると本番のゲームに、次の毎日の実行で加わる
2. 本番の冒険は、毎日の実行（2 時間ごとの行動のバッチなど）で進む。すぐ進めたいときは *Advance game* を master で **Run workflow** から手動実行する（バッチは `act` のまま。その時刻までの行動を進める。`all` はその日の 12 回と番付を、時刻によらずまとめて進める）
3. 番付・もののふ・絵図はサイトで見る
4. 名前・絵を変えるときも、名簿を直す（二つ名は、もとの能力で決まる。手で付けたいときだけ `title` を書く）（引退はない。状態があるもののふの行は消さない）

手元で試す場合は `python scripts/rpg.py --dry-run --actions 4`（名簿のもののふで、記録せずに 1 日分を試す）。

もののふがいない間、毎日の実行は何もしない。

ゲームの状態（`.state/`）は Cloudflare R2 に保存し、リポジトリにはコミットしない（「4. ゲームの状態を R2 に置く」）。

## 2. 開発と本番リリース

- デフォルトブランチは `develop`（#314）。本番は `master`。初回はこの仕組みをマージした master から `develop` を作る。作成時点のセーブを初期値として、以降はそれぞれのブランチで進む。
- 機能の作業ブランチは `develop` から切り、PR の送り先も `develop` にする（PR の送り先の初期値も develop）。
- ゲームを進めるワークフローは *Advance game*（`adventure.yml`。#636）。**Use workflow from** で選んだブランチ（`develop` か `master`。作業ブランチでは動かない）のゲームを、そのブランチのワークフローで進める。
- 本番のゲームは、リリース前の変更が入らないように、**master のワークフローで動かす**（#314）。
  - Worker は本番の `adventure.yml` を master で動かすので、master の `adventure.yml` と `update-game-state.yml` で動く（#637）。R2 を扱う action も、そのゲームのブランチのものを使う
  - 本番の公開は、develop の `pages.yml` が受けたら、master の `pages.yml` に引き継ぐ（`workflow_dispatch` の `after_game`）
- `Closes #番号` は、デフォルトブランチ（develop）へのマージで Issue を閉じる。master へのリリース PR の `Closes` では閉じない。
  本番で確かめてから閉じたい Issue は、develop 宛ての PR に `Refs #番号` を書き、本番で確かめてから手で閉じる
- 本番も開発も、張り出し・行動・番付のバッチに分けて、同じ時刻に起動する（時刻は [DATA_FLOW.md](DATA_FLOW.md) の「ゲームのバッチ」）。抜けた・遅れたときの扱いは [DATA_FLOW.md](DATA_FLOW.md) の「バッチが抜けた・遅れたとき」。
- 本番へは、develop から master への PR でリリースする（release ブランチは作らない。#313）。
  1. develop から `master` への PR を作り、公開対象の Issue を書く（`Closes` では閉じないが、どの Issue を出すかが分かる）。CI（release-check）は、PR のマージ結果に `.state/` がないことと、リリースの版を決められることを確かめる（版は PR のチェックの Summary に出る）
  2. 版を自分で決めるとき（メジャーを上げるときなど）は、PR の本文に `バージョン: v1.0.0` の 1 行を書く
  3. プレビュー（表示される版も）を確かめ、**Create a merge commit** で取り込む。マージ画面の **Delete branch** は押さない（PR の head は develop そのもの）
- リリース PR では、強さの調整と地図の作り直しを確かめる遅いテスト（CI の `balance`）も動く（#876）。必須のチェックではないので、失敗してもマージはできる。失敗したら、マージの前に原因を見て、次のどれにするかを人が決める。地図の作り直し（`RegenerationTest`）の失敗は、地図のファイルと生成の道具が食い違っているので、直してから出す
  - develop で直してから出す（数値が狙いから外れたとき）
  - テストの狙いのほうを見直す（わざと変えた強さのとき）
  - このまま出し、Issue にして次で直す
- リリース PR を開いているあいだに develop へマージすると、その変更もリリースに入る。リリースの中身を固めたいときは、マージを控える。
- master へは直接コミットしない。緊急で直接直すときは、下の手順で Ruleset を一時的に止め、直したあとで master を develop に取り込む（取り込まないと、次のリリースで競合する）。日次処理ではバージョンを更新しない。
- master には Ruleset「master」を付けている（#317）。
  - 変更は PR からだけ（承認は求めない）
  - `lint`・`test`・`release-check` が通らないとマージできない（版を決められないリリース PR も止まる）
  - マージの方法は **Create a merge commit** だけ
  - 強制 push とブランチの削除は禁止
  - 例外（bypass）はない。緊急で master を直接直すときは、Settings → Rules → Rulesets で「master」の Enforcement を Disabled にし、直したら Active に戻す
- バージョンはタグ（`vX.Y.Z`）だけで持つ（`VERSION` ファイルはない。#315）。次の版は `tools/version.py` が決める。
  - 前のリリース（いちばん大きいバージョンのタグ）のあとに取り込んだ PR に `enhancement` が 1 つでもあれば、マイナーを上げる（0.1.4 → 0.2.0）。それ以外のラベルだけなら、リビジョンを上げる（0.1.4 → 0.1.5）
  - リリース PR の本文の `バージョン: vX.Y.Z` があれば、その版にする。確かめるのは形式と、前のリリースより大きいことだけ（ラベルとの整合性は見ない）。本文を書き換えると、チェックがやり直される
  - 前のリリースのあとに取り込んだ PR がなく、版の指定もなければ、release-check が止める（中身のないリリースを防ぐ）
  - サイトの版の表示は、本番が最新のリリースの版（例: `v0.7.0`）、本番 PR のプレビューがマージしたときの版、開発が次に出す予定の版に `-dev` を付けたもの（例: `v0.8.0-dev`。いつも `-dev` を付けるので、本番と見分けられる）。版を決められない（API の一時的な失敗など）ときも公開は止めず、本番は最新のタグ、開発は `dev` を表示する。手元で書き出すと `dev`（`--version` で変えられる）
  - ブラウザのタブに出すアイコン（月・丘・道の絵。`assets/icon/`）も、版で色を変える。版に `dev` が入れば藍（開発・手元）、そうでなければ朱（本番・本番 PR のプレビュー）。タブを見ただけで、本番か開発か分かる（#663）
- リリース PR をマージすると、*Tag release*（`release-tag.yml`）が同じ計算で版を決め、マージコミットにタグを付けて、GitHub のリリースを作る（本文は GitHub が自動で作るリリースノート）。手で付ける必要はない。同じ版でやり直しても重ならない。リリース PR のマージでない push（緊急の直接の修正）では何もしない（#306）

## 3. Cloudflare Pages への公開

Cloudflare Pages で Direct Upload のプロジェクトを作成し、本番ブランチを `master` にする。同じプロジェクトに本番・開発・本番 PR の生成済み HTML を公開する。API トークンは Cloudflare の対象アカウントに絞り、**Account / Cloudflare Pages / Edit** 権限を付ける（R2 と Worker のデプロイにも使う。要る権限は「4.」「5.」）。

| GitHub Actions の種類 | 名前 | 値 |
|---|---|---|
| Secret | `CLOUDFLARE_API_TOKEN` | Cloudflare の API トークン（R2 と Worker のデプロイにも使う。「4.」「5.」） |
| Variable または Secret | `CLOUDFLARE_ACCOUNT_ID` | Cloudflare のアカウント ID |
| Variable | `CLOUDFLARE_PAGES_PROJECT` | Direct Upload プロジェクトの実際の名前 |

`CLOUDFLARE_PAGES_PROJECT` を設定すると、`pages.yml` が Cloudflare にも配信する。GitHub Actions の実行結果の **Summary** に公開 URL が載る。本番 PR のプレビューは、GitHub が作るマージ結果のコードと、R2 の本番の状態で生成する。PR の番号が 123 なら、プレビュー名は `pr-123`。

前の GitHub Pages（移転先への案内）への公開はやめた（#716）。
前の URL（`warriors-road.pages.dev` と `develop.warriors-road.pages.dev`）は、前の Pages プロジェクト `warriors-road` から、同じページの新しい URL に転送している（#791）。転送が止まるので、このプロジェクトは消さない。

## 4. ゲームの状態を R2 に置く

ゲーム（master と develop）の状態（`.state/`）は、ブランチにコミットせず、Cloudflare R2 に保存する。
毎日の実行は R2 から最新を取得して進め、R2 に保存する。サイトの書き出し（`pages.yml`）も R2 の状態を使う（本番 PR のプレビューは master の状態）。
R2 の読み書きは `.github/actions/r2-state`、取得した状態で `.state/` を置き換える手順は `.github/actions/restore-state` にまとめている。

どちらのブランチにも `.state/` はない。
`.state/` は `.gitignore` に入れてあるので、手元で展開してもコミットされない。

- コミットで状態を保存する処理は消した（#630）。develop のワークフローは Variable `R2_STATE_BRANCHES` を読まない。
  master のワークフローは次のリリースまで読むので、それまでは `develop master` のまま変えない（master が外れると、本番の毎日の実行とサイトの書き出しが止まる）。次のリリースのあとは、Variable を消してよい
- PR に `.state/` を入れない。master 宛ての PR に入っていれば CI（release-check）が止める
- 毎日のコミットはないが、毎日の実行は Worker が `workflow_dispatch` で動かすので、60 日動きがないと止まる決まり（`schedule` だけが対象）には当たらない
- Actions の Secret が渡らない PR（Dependabot・フォークなど）では、本番 PR のプレビューは作られない（R2 の状態を取得できないため）

| 項目 | 内容 |
|---|---|
| バケット | `andarigo-state`（標準ストレージクラス） |
| 最新 | `<ゲーム>/latest.tar.gz`（`.state/` の中身を tar.gz にしたもの） |
| スキルの強さ | `<ゲーム>/skill-power.json`（1 日 1 回測った結果。#821。なくなっても、次の測定で作り直される） |
| スナップショット | `<ゲーム>/snapshots/<日時（JST）>-<操作>.tar.gz`（例: `develop/snapshots/2026-11-28T071702+0900-advance.tar.gz`）。保存のたびに先に書き、そのあと最新を置き換える。最新を置き換えられなかったときは消す |
| 初期化の前の状態 | `<ゲーム>/before-reset/<日時（JST）>.tar.gz`（*Reset game* が残す。自動では消えない。#893） |
| 残す期間 | スナップショットはライフサイクルルールで 30 日後に消える（`master/snapshots/`・`develop/snapshots/` だけ。最新は消えない） |
| 認証 | Secret `CLOUDFLARE_API_TOKEN`（**Workers R2 Storage / Edit** を加える）と `CLOUDFLARE_ACCOUNT_ID`。S3 互換 API のキーはトークンから作る（Access Key ID はトークンの ID、Secret Access Key はトークンの値の SHA-256） |
| 重なりの防止 | 同じゲームの実行は `concurrency` で直列にする。そのうえで、取得したときの最新の ETag を `If-Match` に付けて置き換え、別の実行が先に保存していたら止める |
| 古いサイトの公開を防ぐ | R2 ではコミットが増えないので、サイトの公開の直前に、書き出しに使った状態の ETag と R2 の最新を比べ、違えば公開しない（新しい状態の書き出しが公開する） |

本番のゲームは master の `update-game-state.yml` と、master の R2 を扱う action で動くので、それらの変更は master にリリースしてから本番に効く。

- ブランチの `.state/` は使わない（取得した R2 の最新で置き換える）。状態を直すときは、R2 の最新を直す（「前の状態に戻す」と同じく、取得して直し、置き換える）


### 手元で R2 の状態を使う

```sh
npx wrangler r2 object get andarigo-state/develop/latest.tar.gz --file state.tar.gz --remote
rm -rf .state && mkdir .state && tar -xzf state.tar.gz -C .state
python scripts/rpg.py --dry-run --actions 4
```

展開した `.state/` はコミットしない（ゲームのブランチには `.state/` を置かない）。終わったら `rm -rf .state` で消す。

### 前の状態に戻す

実行が重ならない時間に、戻したいスナップショット（Cloudflare ダッシュボードの R2 で一覧できる）を最新に置き換える。

```sh
npx wrangler r2 object get "andarigo-state/develop/snapshots/2026-11-28T071702+0900-advance.tar.gz" --file state.tar.gz --remote
npx wrangler r2 object put andarigo-state/develop/latest.tar.gz --file state.tar.gz --remote
```

初期化の前の状態は `before-reset/<日時（JST）>.tar.gz` にあり、30 日たっても消えない。同じ手順で、`snapshots/…` の代わりにこれを `latest.tar.gz` に置くと、初期化の前に戻る。

### ゲームを初期化する

もののふ（能力の伸び・特性・戦法・禁呪・加護・お金・丸薬・居場所・依頼・成績・日誌・番付・目標）と高札を、すべて最初に戻す（#893）。名簿と、もとの能力は変わらない。

1. https://github.com/ot-nemoto/andarigo/actions/workflows/reset-game.yml を開き、**Run workflow** を押す
2. **Use workflow from** で、初期化するゲームのブランチを選ぶ（`master` が本番、`develop` が開発）
3. **確認** の欄に、選んだブランチの名前（`master` か `develop`）を入力して、緑の **Run workflow** を押す。違う名前なら、何もせずに失敗する

- いつ動かしてもよい。そのあと最初の朝 6 時（JST）から、1 日目が始まる。それまでの行動・番付のバッチは何もせず、サイトには始まる日が出る
- 初期化の前の状態は、R2 の `<ゲーム>/before-reset/` に残る。残せなかったときは初期化しない。戻し方は「前の状態に戻す」
- 目標の戦法は、始まってから 1 回の実行で 5 人ずつ決め直す（150 人で 30 回）
- 開発は、初期化すると本番の 2 倍の速さで進む（[DATA_FLOW.md](DATA_FLOW.md) の「開発のゲームは 2 倍の速さ」。#895）。速さを変えるときは、`update-game-state.yml` の `SPEED` を直して、もう一度初期化する
- 本番で使えるのは、このワークフローを master にリリースしてから

## 5. 毎日の実行を動かす Worker

本番と開発の毎日の実行は、Cloudflare Workers の Cron Trigger から動かす（`cloudflare/scheduler`）。GitHub Actions の `schedule` は使わない。
`schedule` は、公開リポジトリに 60 日動きがないと止まり、開始もいつも数時間遅れていたため。

- Cron は毎時 17 分の 1 つ（`17 * * * *`）。動かすものは時刻で決める（`src/scheduler.js` の `jobsAt`）
  - ジョブごとに、動かすワークフローと起動するブランチ（`workflow_dispatch` の ref）と入力を持つ。`adventure.yml`（`WORKFLOW`）を、本番は master（`PRODUCTION`）で時刻ごとのバッチを、開発は develop（`DEVELOPMENT`）で毎時 `act` を付けて動かす（#637・#895）。JST 4:17（`SKILL_HOUR`）は、どちらも `skill-power.yml`（スキルの強さの測定。#821）を動かす
  - どの時刻にどのバッチを動かすかは [DATA_FLOW.md](DATA_FLOW.md) の「ゲームのバッチ」。片方が失敗しても、もう片方は動かす。本番にバッチのない時刻は、開発だけを動かす
  - トークンの期限は、JST 7:17（`DAILY_HOUR`）に確かめる
- 設定は `cloudflare/scheduler/wrangler.toml`（リポジトリ・Cron）。URL では呼べない（`workers_dev = false`）
- GitHub のトークンは fine-grained PAT。権限は、このリポジトリの Actions の Read and write だけ。Worker の Secret `GITHUB_TOKEN` に置き、リポジトリには置かない
- トークンの期限まで 30 日を切ると、Worker が `token-expiry.yml` を動かし、Issue「毎日の実行を動かす Worker の GitHub のトークンを作り直す」を作らせる（開いていれば作らない。Issue は `GITHUB_TOKEN` で作るので、PAT に Issues の権限は要らない）
- 費用は無料プランの範囲（Cron Trigger はアカウントごとに 5 つまで。この Worker は 1 つ使う。呼び出しは 1 日 24 回で、ワークフローを動かすのは 1 日 43 回（本番のバッチ 17 回・開発のバッチ 24 回・スキルの測定 2 回）。期限が近いときは `token-expiry.yml` も）
- Worker は、develop に `cloudflare/scheduler/` の変更が入ると、*Deploy scheduler Worker*（`deploy-scheduler.yml`）がテスト（`npm test`）のあとでデプロイする。Actions から手で動かすこともできる（develop だけ）
  - master への push ではデプロイしない（Worker は 1 つで develop の内容を出す。リリースのマージで古い Worker に戻さないため）
  - デプロイには、Secret `CLOUDFLARE_API_TOKEN`（「3. Cloudflare Pages への公開」と同じトークン）を使う。**Workers Scripts / Edit** が要る。今のトークンには、ほかに **Account Settings / Read**・**Workers Observability / Edit** も付いている（この 2 つが要るかは確かめていない）
  - develop 以外のブランチから手で動かすと、ジョブは skipped になり、デプロイしない（実行は成功の表示になる）
  - Worker の Secret `GITHUB_TOKEN` はデプロイでは変わらない。初めてのデプロイと Secret を置くのは、手元で行う（下の「初めてデプロイする」）
- ワークフローのファイル名や起動するブランチを変えたら `src/scheduler.js` の `WORKFLOW`・`PRODUCTION`・`DEVELOPMENT`、リポジトリの名前を変えたら `wrangler.toml` の `REPOSITORY` とトークンの対象を直す

### 初めてデプロイする

1. GitHub → Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → Generate new token
   - Expiration は 1 年
   - Repository access は **Only select repositories** で `andarigo` だけ
   - Permissions の Repository permissions で **Actions** を **Read and write**（Metadata の Read は自動で付く）
2. Cloudflare のダッシュボード → Workers & Pages で、ほかの Worker の Cron Trigger（Settings → Trigger events）と合わせて 5 つに収まるかを確かめる
3. 手元でデプロイし、トークンを Secret に置く（wrangler で Cloudflare にログインしておく）

   ```sh
   cd cloudflare/scheduler
   npx wrangler@4.168.0 deploy
   npx wrangler@4.168.0 secret put GITHUB_TOKEN   # 1 のトークンを貼る
   ```

4. 次のバッチの時刻（例: 7:17）に、Actions で *Advance game* が本番と開発の 2 つ（実行の名前は `Advance game (master, act)`・`Advance game (develop, act)`）、`workflow_dispatch` で動くことを確かめる。
   Worker の実行の記録は、ダッシュボードの Worker の **Observability**（ログ）で見られる

すぐ試すときは、手元で Cron を起こす（本当に 2 つのワークフローが動く。同じ日の 2 回目の実行では、ゲームは進まない）。

```sh
cd cloudflare/scheduler
printf 'GITHUB_TOKEN=%s\n' '<トークン>' > .dev.vars   # .gitignore に入っている。試したら消す
npx wrangler@4.168.0 dev --test-scheduled
curl "http://localhost:8787/__scheduled?cron=17+22+*+*+*"   # 別の端末で
rm .dev.vars
```

### トークンを作り直す

Issue「毎日の実行を動かす Worker の GitHub のトークンを作り直す」ができたら（GitHub からメールが届く）、期限までに行う。

1. GitHub → Settings → Developer settings → Fine-grained tokens で、そのトークンの **Regenerate token** を押す（期限は 1 年。権限はそのまま）。古いトークンはすぐ使えなくなるので、続けて 2 を行う
2. `cd cloudflare/scheduler && npx wrangler@4.168.0 secret put GITHUB_TOKEN` で、新しいトークンに置き換える
3. Issue を閉じる（置き換えずに閉じると、期限までは次の日にまた作られる。**期限が切れたあとは、Worker が GitHub を呼べないので作られない**。置き換えてから閉じる）

### 止まったとき

- 開発サイトの日付が進んでいない、または Actions に毎時 17 分ごろの実行がなければ、ダッシュボードの Worker の Observability でログを見る
  - `HTTP 401`: トークンが切れたか、消された。「トークンを作り直す」を行う
  - `HTTP 403` / `404`: トークンの権限か対象のリポジトリ、`wrangler.toml` の `REPOSITORY`、ワークフローのファイル名が違う
  - ログがない: Worker か Cron Trigger が消えた。「初めてデプロイする」の 3 を行う
- 直すまでは、Actions から手で *Run workflow* する（バッチは `act`）。抜けた回は、次の実行でまとめて進む（[DATA_FLOW.md](DATA_FLOW.md) の「バッチが抜けた・遅れたとき」）
- GitHub の API の一時的な失敗なら、次のバッチ（1〜2 時間後）で自然に戻る

## 6. 外から使っているものの版を上げる

Python・Worker に、ライブラリの依存はない。外から使っているのは次のもの。

| もの | 書いてある場所 | 上げ方 |
| --- | --- | --- |
| GitHub Actions | `.github/workflows/`・`.github/actions/` の `uses:` | Dependabot が月 1 回、1 つの PR（develop 宛て・Label `ci`）にまとめて出す（`.github/dependabot.yml`） |
| Ruff | `pages.yml` の `RUFF_VERSION` | 手で上げる |
| wrangler | `pages.yml`・`deploy-scheduler.yml` とこの文書の `wrangler@…` | 手で、すべて同じ版に上げる |
| Python・Node | ワークフローの `python-version`・`node-version` | 手で上げる |

Dependabot の PR は、次のように扱う（Issue は作らなくてよい）。

1. 上がる版のリリースノートを読み、破壊的な変更が今の使い方に当たらないか確かめる
2. CI が成功していれば、develop にマージする。PR の CI で動くのは checkout と setup-python だけで、ほかの Action は動かない
3. マージのあと、開発の *Publish site* と *Advance game* の成功を確かめてから、本番にリリースする（本番の公開と毎日の実行は、master のワークフローで動く）

`.github/actions/` に action を足すときは、何もしなくてよい（`dependabot.yml` の `/.github/actions/*` に当たる）。

## トラブルシューティング

| 症状 | 原因 |
|---|---|
| 警告 `…を進められませんでした: …`（ジョブが失敗する） | そのもののふだけの失敗（状態ファイルが読めないなど）。ほかのもののふは進んでいる。警告の中身を確認して、もう一度実行する |
| 手動実行が `Cancelled` になる | 同じ `concurrency` グループ（毎日の実行を含む）で待てるのは 1 件だけで、さらに後から起動した実行が先の待機中の実行を置き換える。1 件終わってから次を実行する（取り消された分はもう一度実行する） |
| 毎日の実行やテストが `名簿に誤りがあります` で止まる | `world/roster.json` の誤り（ID・名前の重なり、名前・二つ名の長さ、知らない項目、開いていない最初の町、120 人を超える）。メッセージの行を直す |
| 毎日の実行が `名簿（world/roster.json）にないもののふの状態があります` で止まる | 状態があるもののふの行を名簿から消した。引退はないので、名簿に戻す |
| `….json が JSON として読めません` / `読めません`（ジョブが失敗する） | 状態のファイルが壊れた。R2 のスナップショットから直前の正しい状態に戻す（「前の状態に戻す」） |
| 毎日の実行がバッチの時刻（毎時 17 分ごろ）に動いていない（サイトの日付が進まない） | Worker が止まっている。「5. 毎日の実行を動かす Worker」の「止まったとき」 |
| Issue「毎日の実行を動かす Worker の GitHub のトークンを作り直す」ができた | Worker のトークンの期限が 30 日を切った。「5. 毎日の実行を動かす Worker」の「トークンを作り直す」 |
| `R2 に <ゲーム> の状態（<ゲーム>/latest.tar.gz）がありません` | R2 の最新が消えた。「前の状態に戻す」で、スナップショットを最新に置く |
| `セーブが別の実行で更新されています`（R2 に保存するとき） | 取得してから保存するまでに、別の実行が R2 の最新を置き換えた。もう一度実行する |
| `<ゲーム> に .state/heroes/ がありません` | （次のリリースまでの master のワークフローだけ）master が `R2_STATE_BRANCHES` から外れている。Variable を直してから、もう一度実行する |
| release-check が `master 宛ての PR に .state/ が含まれています` で失敗する | develop に `.state/` が入った。develop 宛ての PR で `git rm -r --cached .state` してから、リリースし直す |
| *Tag release* が `タグ v… は別のコミット（…）に付いています` で失敗する | その版のタグが、手で別のコミットに付けられている。タグを確かめて、リリース PR の本文の `バージョン:` で別の版を指定し、リリースし直す |
| release-check が `前のリリースのあとに取り込んだ PR がありません` で失敗する | 公開する変更がない。develop に変更を入れてからリリースする |
| release-check が `「バージョン:」の版は…` / `…より大きくありません` で失敗する | リリース PR の本文の `バージョン:` の書き方か版が違う。`v1.2.3` の形で、前のリリースより大きい版を書く（書き換えるとチェックがやり直される） |
| master 宛ての PR のマージボタンが押せない | 必須のチェック（`lint`・`test`・`release-check`）が通っていない。release-check なら、版を決められるか（上の 2 行）と、`.state/` が入っていないかを確かめる |
| master への push が `GH013: Repository rule violations` で拒まれる | Ruleset「master」で、直接の push を禁止している。develop から PR でリリースする。緊急で直すときは「2. 開発と本番リリース」の手順で Ruleset を一時的に Disabled にする。毎日の実行などの保存で出たときは、master が `R2_STATE_BRANCHES` から外れている（次のリリースまでの master のワークフローだけ。Variable を直す） |
| `Cloudflare の API トークンを確かめられませんでした` | `CLOUDFLARE_API_TOKEN` が無効、または呼び出し元のワークフローから Secret が渡されていない |
| 毎日の実行が数分遅れる | Cloudflare の Cron Trigger は、数分遅れることがある。Actions のジョブの開始も待たされることがある |
