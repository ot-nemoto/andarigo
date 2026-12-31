import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";

import { readFileSync } from "node:fs";

import { CRON, EXPIRY_WORKFLOW, daysLeft, jobsAt, parseExpiration, run } from "../src/scheduler.js";

const env = { REPOSITORY: "owner/repo", GITHUB_TOKEN: "token" };
// UTC 22 時に動かす行動のバッチ（本番・開発の順。ブランチで見分ける）
const DAILY = ["master", "develop"];
const NOW = new Date("2027-01-01T00:00:00Z");
// トークンの期限を確かめる時（UTC 22:17 = JST 7:17）
const DAILY_NOW = new Date("2026-12-31T22:17:00Z");

describe("parseExpiration", () => {
  it("UTC の形を読む", () => {
    assert.equal(parseExpiration("2027-11-29 07:17:00 UTC").toISOString(), "2027-11-29T07:17:00.000Z");
  });
  it("時差の付いた形を読む", () => {
    assert.equal(parseExpiration("2027-11-29 07:17:00 +0900").toISOString(), "2027-11-28T22:17:00.000Z");
    assert.equal(parseExpiration("2027-11-29 07:17:00 -05:00").toISOString(), "2027-11-29T12:17:00.000Z");
  });
  it("ない・読めないときは null", () => {
    assert.equal(parseExpiration(null), null);
    assert.equal(parseExpiration(""), null);
    assert.equal(parseExpiration("2027/11/29"), null);
    assert.equal(parseExpiration("2027-13-40 00:00:00 UTC"), null);
  });
});

describe("daysLeft", () => {
  it("残りの日数を切り捨てで数える", () => {
    assert.equal(daysLeft(new Date("2027-01-31T00:00:00Z"), NOW), 30);
    assert.equal(daysLeft(new Date("2027-01-30T23:59:59Z"), NOW), 29);
    assert.equal(daysLeft(new Date("2026-12-31T00:00:00Z"), NOW), -1);
  });
});

describe("jobsAt", () => {
  it("本番は JST の時刻ごとに決まったものを、開発は毎時、行動のバッチを動かす", () => {
    const jst = {};
    for (let utc = 0; utc < 24; utc++) {
      const names = (ref) => jobsAt(utc).filter((j) => j.ref === ref).map((j) => j.inputs?.batch ?? j.workflow);
      jst[(utc + 9) % 24] = names("master");
      assert.deepEqual(names("develop"), utc === 19 ? ["skill-power.yml", "act"] : ["act"]); // JST 4 時は測定も
      assert.ok(jobsAt(utc).every((j) => ["master", "develop"].includes(j.ref)));
    }
    assert.deepEqual(jst, {
      0: ["board"],
      1: ["act"],
      2: ["duel"],
      3: ["act"],
      4: ["skill-power.yml"],
      5: ["act"],
      6: ["board"],
      7: ["act"],
      8: [],
      9: ["act"],
      10: [],
      11: ["act"],
      12: ["board"],
      13: ["act"],
      14: [],
      15: ["act"],
      16: [],
      17: ["act"],
      18: ["board"],
      19: ["act"],
      20: [],
      21: ["act"],
      22: [],
      23: ["act"],
    });
  });
});

describe("jobsAt のジョブ", () => {
  it("本番も開発も、adventure.yml をそのブランチでバッチ付きで動かす（本番が先）", () => {
    assert.deepEqual(jobsAt(22), [
      { workflow: "adventure.yml", ref: "master", inputs: { batch: "act" } },
      { workflow: "adventure.yml", ref: "develop", inputs: { batch: "act" } },
    ]);
    assert.deepEqual(jobsAt(21), [
      { workflow: "adventure.yml", ref: "master", inputs: { batch: "board" } },
      { workflow: "adventure.yml", ref: "develop", inputs: { batch: "act" } },
    ]);
    assert.deepEqual(jobsAt(17), [
      { workflow: "adventure.yml", ref: "master", inputs: { batch: "duel" } },
      { workflow: "adventure.yml", ref: "develop", inputs: { batch: "act" } },
    ]);
  });

  it("スキルの強さは、別のワークフローを入力なしで動かす", () => {
    assert.deepEqual(jobsAt(19), [
      { workflow: "skill-power.yml", ref: "master" },
      { workflow: "skill-power.yml", ref: "develop" },
      { workflow: "adventure.yml", ref: "develop", inputs: { batch: "act" } },
    ]);
  });

  it("呼ぶたびに別のオブジェクトを返す（書き換えても次の呼び出しに残らない）", () => {
    jobsAt(22)[0].inputs.batch = "board";
    assert.deepEqual(jobsAt(22)[0], { workflow: "adventure.yml", ref: "master", inputs: { batch: "act" } });
  });
});

describe("run", () => {
  let calls;
  let original;
  let respond;

  beforeEach(() => {
    calls = [];
    original = globalThis.fetch;
    respond = () => new Response(null, { status: 204 });
    globalThis.fetch = async (url, init) => {
      const workflow = url.match(/workflows\/([^/]+)\/dispatches$/)[1];
      const body = JSON.parse(init.body);
      // 毎日の実行はブランチ（ref）で、token-expiry.yml はワークフローの名前で見分ける
      const job = workflow === EXPIRY_WORKFLOW ? workflow : body.ref;
      calls.push({ url, workflow, job, init, body });
      return respond(job);
    };
  });
  afterEach(() => {
    globalThis.fetch = original;
  });

  const withExpiration = (value) => () =>
    new Response(null, { status: 204, headers: { "GitHub-Authentication-Token-Expiration": value } });

  it("行動のバッチを、本番は master で、開発は develop で動かす", async () => {
    await run(env, DAILY_NOW);
    assert.deepEqual(
      calls.map((c) => c.job),
      DAILY,
    );
    for (const call of calls) {
      assert.equal(call.url, `https://api.github.com/repos/owner/repo/actions/workflows/${call.workflow}/dispatches`);
      assert.equal(call.init.method, "POST");
      assert.equal(call.init.headers.Authorization, "Bearer token");
    }
    assert.deepEqual(
      calls.map((c) => c.body),
      [
        { ref: "master", inputs: { batch: "act" } },
        { ref: "develop", inputs: { batch: "act" } },
      ],
    );
  });

  it("ほかの時は、その時のバッチだけを動かし、トークンの期限は確かめない", async () => {
    respond = withExpiration("2027-01-02 00:00:00 UTC");
    calls = [];
    await run(env, new Date("2027-01-01T04:17:00Z")); // JST 13:17
    assert.deepEqual(
      calls.map((c) => [c.workflow, c.body]),
      [
        ["adventure.yml", { ref: "master", inputs: { batch: "act" } }],
        ["adventure.yml", { ref: "develop", inputs: { batch: "act" } }],
      ],
    );
  });

  it("本番に動かすもののない時は、開発だけを動かす", async () => {
    await run(env, new Date("2027-01-01T01:17:00Z")); // JST 10:17
    assert.deepEqual(
      calls.map((c) => c.body),
      [{ ref: "develop", inputs: { batch: "act" } }],
    );
  });

  it("wrangler.toml の Cron は毎時 1 つ", () => {
    const toml = readFileSync(new URL("../wrangler.toml", import.meta.url), "utf8");
    assert.deepEqual(JSON.parse(toml.match(/^crons = (\[.*\])$/m)[1]), [CRON]);
  });

  it("期限まで 30 日以上あれば、token-expiry.yml を動かさない", async () => {
    respond = withExpiration("2027-01-31 00:00:00 UTC");
    await run(env, DAILY_NOW);
    assert.deepEqual(
      calls.map((c) => c.job),
      DAILY,
    );
  });

  it("期限まで 30 日を切ったら、残りの日数を渡して token-expiry.yml を動かす", async () => {
    respond = withExpiration("2027-01-30 00:00:00 UTC");
    await run(env, DAILY_NOW);
    assert.deepEqual(
      calls.map((c) => c.job),
      [...DAILY, EXPIRY_WORKFLOW],
    );
    assert.deepEqual(calls[2].body, { ref: "develop", inputs: { days: "29", expires: "2027-01-30 00:00:00 UTC" } });
  });

  it("期限を読めなければ、token-expiry.yml を動かさない", async () => {
    respond = withExpiration("2027/01/10");
    await run(env, DAILY_NOW);
    assert.deepEqual(
      calls.map((c) => c.job),
      DAILY,
    );
  });

  it("期限が片方の応答にしかなくても、その期限で判定する", async () => {
    respond = (job) =>
      job === DAILY[0] ? withExpiration("2027-01-10 00:00:00 UTC")() : new Response(null, { status: 204 });
    await run(env, DAILY_NOW);
    assert.deepEqual(
      calls.map((c) => c.job),
      [...DAILY, EXPIRY_WORKFLOW],
    );
  });

  it("毎日の実行が 2 つとも失敗しても、失敗した応答の期限で判定する", async () => {
    const headers = { "GitHub-Authentication-Token-Expiration": "2027-01-10 00:00:00 UTC" };
    respond = (job) =>
      job === EXPIRY_WORKFLOW ? new Response(null, { status: 204 }) : new Response("Not Found", { status: 404, headers });
    await assert.rejects(run(env, DAILY_NOW), (e) => {
      assert.match(e.message, /adventure\.yml（master）を動かせませんでした: HTTP 404/);
      assert.match(e.message, /adventure\.yml（develop）を動かせませんでした: HTTP 404/);
      return true;
    });
    assert.deepEqual(
      calls.map((c) => c.job),
      [...DAILY, EXPIRY_WORKFLOW],
    );
  });

  it("片方が失敗しても、もう片方は動かし、最後に失敗する", async () => {
    respond = (job) =>
      job === DAILY[0] ? new Response("Bad credentials", { status: 401 }) : new Response(null, { status: 204 });
    await assert.rejects(run(env, DAILY_NOW), (e) => {
      assert.match(e.message, /adventure\.yml（master）を動かせませんでした: HTTP 401 Bad credentials/);
      return true;
    });
    assert.deepEqual(
      calls.map((c) => c.job),
      DAILY,
    );
  });

  it("token-expiry.yml を動かせなければ失敗する", async () => {
    respond = (job) =>
      job === EXPIRY_WORKFLOW
        ? new Response("Not Found", { status: 404 })
        : withExpiration("2027-01-10 00:00:00 UTC")();
    await assert.rejects(run(env, DAILY_NOW), /token-expiry\.yml（develop）を動かせませんでした: HTTP 404/);
  });
});
