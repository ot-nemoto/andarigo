# データの流れ

どの workflow（とスクリプト）が、どのファイルを読み書きし、それが何に使われるかをまとめます。

## 全体図

```mermaid
flowchart LR
    subgraph daily["adventure.yml（Cloudflare の Worker が、本番は master、開発は develop で動かす。起動したブランチのゲームを進める）"]
        direction TB
        rpg["rpg.py（world.py・game.py・store.py・view.py）<br/>現役のもののふを全員 1 日進める"]
        commit["Save state to R2<br/>（R2 の最新を置き換える。コミットしない）"]
        rpg ==> commit
    end

    roster[("world/roster.json<br/>名簿（名前・絵）")]

    subgraph state[".state/（R2 の master/latest.tar.gz）"]
        heroState[("heroes/&lt;id&gt;.json<br/>もののふごとの状態・スキル・日誌・番付")]
    end

    world[("world/*.json<br/>戦いの決まり・MAP・敵・スキル・依頼")]
    site["サイト（Cloudflare Pages）<br/>pages.yml の website.py が書き出す<br/>地図・番付・もののふの詳細など"]

    world --> rpg
    heroState <-->|"前日の状態を読み、今日の分を書く"| rpg
    heroState -->|"冒険の様子"| site
    world --> site
    roster -->|"名簿のもののふ（足したもののふは状態を作る）"| rpg
```

- 太線（`adventure.yml` の中）: ステップの実行順。各ステップの実行条件は下の「毎日の workflow の処理順」を参照
- 実線: データの読み書き
- 手動で進めるときも毎日の workflow と同じ `concurrency` グループで、状態の書き込みが重ならないようにしている
- `.state/` はリポジトリにコミットせず Cloudflare R2 に置く（下の「状態を R2 に置く」）。図の `.state/` は、R2 から取得して展開したもの

## ファイルごとの役割

| ファイル | 書き込み元 | 中身 | 使い道 |
|---|---|---|---|
| `world/*.json` | 人（手で編集） | テキスト RPG の世界（戦いの決まり・能力の型・スキル・MAP・敵・口入れ屋の依頼）。形式は README の「世界を広げる」 | `rpg.py` の入力（読み込むときに `world.py` で検証する） |
| `world/roster.json` | 人（手で編集。PR でマージ） | もののふの名簿（ID・名前・立ち絵・背景。手で付ける二つ名）。最大 30 人 | 毎日の更新の対象。名前はここから読む。二つ名は、書いていなければ、もとの能力と `season.json` の `titles` で決まる。立ち絵・背景はサイトの書き出しが読む（絵は `assets/img/`） |
| `.state/heroes/<id>.json` | `rpg.py` | もののふの状態（能力・スキル・場所・生命・お金・依頼・番付など）と直近 30 日の日誌 | 翌日の続きと、サイトの表示 |
| `.state/members.json` | `rpg.py`（実行のたび） | 加わったもののふの ID と、これまでの名前 | 状態が消えたもののふを作り直さない。日誌の前の名前を今の名前で出す |
| `.state/guild.json` | `rpg.py`（実行のたび） | 町ごとの口入れ屋の高札（日をまたいで残る。受付中・受注中・達成・失敗）と、いちばん新しい糶の結果 | もののふが依頼を受ける（糶で決まる。高札のバッチが張り出した高札を行動のバッチが読み、行動ごとに糶をして結果を残す）。サイトの口入れ屋のページで、受付が終わる時刻と受けたもののふを出す |
| サイト（Cloudflare Pages） | `website.py`（`pages.yml`） | 地図・番付・口入れ屋の今日の依頼・もののふの詳細の HTML（`.state/` と `world/` から書き出す。コミットしない） | ブラウザで見る |

`.state/` の各ファイルの JSON 構成・項目の意味・例は [STATE_FORMAT.md](STATE_FORMAT.md) を参照してください。

保持期間:
- `heroes/<id>.json` は実行のたびに上書きします（日誌は直近 30 日分）。名簿に足したもののふは、加えたあとの最初の実行で作ります。

## 毎日の workflow の処理順

下の図は、1 日分をまとめて進めるとき（`rpg.py` の `--batch all`。手で動かすとき）の順。毎日の実行は、同じ処理を下の「ゲームのバッチ」に分けて動かす。

```mermaid
sequenceDiagram
    autonumber
    participant WF as adventure.yml
    participant RP as rpg.py
    participant S as .state/*
    participant M as R2

    Note over WF,RP: テストは流さない（push・PR のときの CI で確かめ、develop・master はルールセットでその成功を要する）。もののふがいなければ何もしない
    WF->>RP: 実行
    RP->>S: 名簿（world/roster.json）のもののふの状態を読む（ないもののふは作る。名前は名簿のもの、能力はもののふの ID で決まる）
    loop 現役のもののふごと（失敗はもののふごとに隔離）
        RP->>S: heroes/<id>.json を 1 日分進める（行動回数は毎日同じ、出来事は乱数。処理済みなら進めない。実行されなかった日があればさかのぼって進める）
    end
    RP->>S: 進めたもののふ全員の総当たり戦で、その日の番付を決めて heroes/<id>.json に書く
    Note over WF,M: 保存は前のステップが失敗しても実行（!cancelled()）
    WF->>M: .state/* を tar.gz にまとめ、R2 にスナップショットを書いてから最新を置き換える
```

### ゲームのバッチ

本番と開発のゲーム（`adventure.yml` を master・develop で起動する）は、上の処理を時刻ごとのバッチに分けて、同じ時刻に動かす（`rpg.py --batch`。#637）。バッチは `board`・`act`・`duel` の 3 つで、糶だけのバッチはない（糶は行動のバッチの中でする）。
ゲームの 1 日は 6 時の張り出しで始まり、0〜5 時の実行は前の日付の 1 日に入る。どのバッチも状態を読み、R2 に保存するところは同じ。
1 日の行動は 12 回（7:17 から 2 時間ごと、JST の奇数時）で、3 行動ごとに高札の張り出しがある（6・12・18・0 時）。糶は行動ごとに、行動の前にする（依頼は何回でも受けられる。道場で特性を学ぶ・戦法を覚えるのは、張り出しの回ごとに 1 回）。
番付は 2:17 で、その日の 10 回目の行動（1:17）のあとに決める。11・12 回目の行動（3:17・5:17）は番付のあとに続く。番付のバッチが抜けた・失敗した日は、次のバッチ（ふつうは翌日の 6:17 の張り出し）が、その日の終わりの状態で番付を決める（#645）。
張り出しの回より前の行動が残っているもののふがいるときは、張り出しのバッチは何もせず、行動のバッチが前の回から順に張り出し・糶・行動をまとめて行う（前の回を、あとの回の高札で進めないため）。

| 時刻（JST） | バッチ | すること | 公開 |
|---|---|---|---|
| 6:17・12:17・18:17・0:17 | `board` | 全部の町の高札を張り出す（達成した依頼・受付の終わった依頼をはがし、空いた枠に貼る。失敗した依頼は受付中に戻す） | しない |
| 7:17 から 2 時間ごと（5:17 まで） | `act` | その時刻までの行動を進める（1 回に 1 行動。行動ごとに、先に糶をして結果を `guild.json` の `auction` に残す）。さかのぼって進めた前の日の番付も決める | する |
| 2:17 | `duel` | その日を進めたもののふ全員の総当たりの番付 | する |

毎日の実行が終わると（成功・失敗にかかわらず）、`pages.yml` が `workflow_run` で動き、ゲームのブランチ（`adventure.yml` を起動したブランチ）の先端のコードで CI（リンター・フォーマット・テスト）を確かめる。通ったら、R2 の最新の状態からサイトを書き出して公開する。

## 状態を R2 に置く

ゲーム（master と develop）は、`.state/` の中身を tar.gz にまとめて Cloudflare R2 に置く（設定は [SETUP.md](SETUP.md) の「4. ゲームの状態を R2 に置く」）。

```mermaid
sequenceDiagram
    autonumber
    participant R2 as R2（<ゲーム>/latest.tar.gz）
    participant L as load-state
    participant G as run-game（rpg.py）
    participant S as save-state
    participant P as pages.yml

    L->>R2: 最新と ETag を取得
    L->>G: アーティファクトで渡す（トークンは渡さない）
    G->>G: .state/ を置き換えて進める
    G->>S: 進めた .state/ をアーティファクトで渡す
    S->>R2: snapshots/<日時>-<操作>.tar.gz を書く
    S->>R2: ETag が取得したときと同じなら latest.tar.gz を置き換える
    P->>R2: 最新を取得して、サイトを書き出す
```

- ブランチにはコミットしないので、毎日の実行のあとの公開は、ブランチの先端のコミットと R2 の最新で書き出す
- 取得した状態で `.state/` を置き換える手順は、run-game と、サイトの書き出し（`pages.yml` の publish・cloudflare-build）で同じ（`.github/actions/restore-state`）
- スナップショットは 30 日で消える（ライフサイクルルール）

## もののふを足す・変える

もののふは名簿（`world/roster.json`）を PR で直して足す・変える。次の実行で反映される。
