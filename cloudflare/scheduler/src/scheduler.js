// 毎日の実行（本番と開発）を workflow_dispatch で動かす（#325）。開発は、高札の張り出し・行動（糶を含む）・番付のバッチごとに時刻を分ける（#610〜#612）。
// GitHub Actions の schedule は、公開リポジトリに 60 日動きがないと止まり、開始も数時間遅れることがあるので、Cloudflare の Cron Trigger から動かす。
// トークンの期限が近いと、token-expiry.yml を動かして「トークンを作り直す」Issue を作らせる（PAT に Issues の権限を持たせないため）。

// ジョブは { workflow, ref, inputs }。workflow_dispatch は、ref（ブランチ）にあるワークフローのファイルで動く（#636）
// 開発: adventure.yml を develop で動かす（起動したブランチのゲームを進める）。
// 本番: master に adventure.yml が入る（リリース）までは、今までどおり master-adventure.yml を develop で動かす
// （中で master の update-game-state.yml を呼ぶ。#314）。リリースのあとで adventure.yml（master）に切り替える（#636 の段階 3）
export const DEVELOPMENT = { workflow: "adventure.yml", ref: "develop" };
export const PRODUCTION = { workflow: "master-adventure.yml", ref: "develop" };
// token-expiry.yml を動かすブランチ（デフォルトブランチ）
export const DEFAULT_REF = "develop";
// Cron は 1 つ（毎時 17 分。wrangler.toml）。動かすものは、時刻（UTC の時）で決める（#610・#611）。JST は UTC+9
export const CRON = "17 * * * *";
// 本番を動かし、トークンの期限も確かめる時（UTC 22 時 = JST 7:17）。本番は、master にバッチが入るまで全部をまとめて動かす（#609）
export const DAILY_HOUR = 22;

/** UTC の hour 時に動かすジョブ（{ workflow, ref, inputs }）の一覧（ない時は空）。 */
export function jobsAt(hour) {
  const jobs = [];
  if (hour === DAILY_HOUR) jobs.push({ ...PRODUCTION });
  const batch =
    hour % 2 === 0
      ? "act" // JST の奇数時（7・9・…・5 時）: 行動
      : { 21: "board", 3: "board", 9: "board", 15: "board", 17: "duel" }[hour]; // 6・12・18・0 時 高札の張り出し・2 時 番付（#612）
  if (batch) jobs.push({ ...DEVELOPMENT, inputs: { batch } });
  return jobs;
}

export const EXPIRY_WORKFLOW = "token-expiry.yml";
export const WARN_DAYS = 30;

const DAY = 24 * 60 * 60 * 1000;

// 応答ヘッダー GitHub-Authentication-Token-Expiration（例: "2027-11-29 07:17:00 UTC" / "2027-11-29 07:17:00 +0900"）
const EXPIRATION = /^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}) (UTC|[+-]\d{2}:?\d{2})$/;

/** 期限の文字列を Date に。読めなければ null。 */
export function parseExpiration(value) {
  const match = EXPIRATION.exec((value ?? "").trim());
  if (!match) return null;
  const [, day, time, zone] = match;
  const offset = zone === "UTC" ? "Z" : zone.replace(/^([+-]\d{2}):?(\d{2})$/, "$1:$2");
  const date = new Date(`${day}T${time}${offset}`);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** 期限までの残りの日数（切り捨て。過ぎていれば負）。 */
export function daysLeft(expiration, now) {
  return Math.floor((expiration.getTime() - now.getTime()) / DAY);
}

/** workflow を ref で workflow_dispatch する。返すのは、成功したかと、応答のトークンの期限（失敗した応答にも付く）。 */
async function dispatch(env, { workflow, ref, inputs }) {
  const response = await fetch(`https://api.github.com/repos/${env.REPOSITORY}/actions/workflows/${workflow}/dispatches`, {
    method: "POST",
    headers: {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${env.GITHUB_TOKEN}`,
      "Content-Type": "application/json",
      "User-Agent": "warriors-road-scheduler",
      "X-GitHub-Api-Version": "2022-11-28",
    },
    body: JSON.stringify(inputs ? { ref, inputs } : { ref }),
  });
  const expiration = response.headers.get("github-authentication-token-expiration");
  if (response.ok) {
    console.log(`${workflow}（${ref}）を動かしました`);
    return { error: null, expiration };
  }
  const text = (await response.text()).replace(/\s+/g, " ").trim().slice(0, 300);
  const error = new Error(`${workflow}（${ref}）を動かせませんでした: HTTP ${response.status} ${text}`);
  console.error(error.message);
  return { error, expiration };
}

/** now の時（UTC）に動かすものを動かし、DAILY_HOUR なら、トークンの期限が近いときに token-expiry.yml も動かす。どれかが失敗したら、最後に例外を投げる（Worker の失敗として記録される）。 */
export async function run(env, now = new Date()) {
  const hour = now.getUTCHours();
  const jobs = jobsAt(hour);
  if (!jobs.length) {
    console.log(`UTC ${hour} 時に動かすものはありません`);
    return;
  }
  const errors = [];
  let expiration = null;
  // 片方が失敗しても、もう片方は動かす。期限は失敗した応答からも読む（ワークフローの名前が違うなどで、トークンは有効なとき）
  for (const job of jobs) {
    const result = await dispatch(env, job);
    if (result.error) errors.push(result.error);
    expiration = result.expiration ?? expiration;
  }

  // 期限は 1 日 1 回だけ確かめる（token-expiry.yml を 1 日に何度も動かさない）
  if (hour === DAILY_HOUR) {
    const expires = parseExpiration(expiration);
    if (expires) {
      const days = daysLeft(expires, now);
      console.log(`トークンの期限: ${expiration}（残り ${days} 日）`);
      if (days < WARN_DAYS) {
        const result = await dispatch(env, {
          workflow: EXPIRY_WORKFLOW,
          ref: DEFAULT_REF,
          inputs: { days: String(days), expires: expiration },
        });
        if (result.error) errors.push(result.error);
      }
    } else if (expiration) {
      console.warn(`トークンの期限を読めませんでした: ${expiration}`);
    }
  }

  if (errors.length) {
    throw new AggregateError(errors, errors.map((e) => e.message).join(" / "));
  }
}
