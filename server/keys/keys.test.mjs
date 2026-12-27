// The server against a stand-in for Stripe, and its keys against the code that FastChrome ships.
import assert from "node:assert/strict";
import { generateKeyPairSync } from "node:crypto";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import { encode, loadPrivateKey, makeKey, publicHalf } from "./keys.mjs";
import { app, keysFor, limiter } from "./server.mjs";

const der = () => generateKeyPairSync("ed25519").privateKey.export({ format: "der", type: "pkcs8" }).toString("base64");
const signingKey = loadPrivateKey(der());
const LINK = "plink_1UpVZrJkk5ziIAS5KZOPsI7X";
const ORDER = "cs_live_a1B2c3D4e5F6g7H8i9J0k1L2";

const source = readFileSync(new URL("../../extension/pro.js", import.meta.url), "utf8");
const checkCode = (publicKey) => vm.runInContext(
  source.slice(0, source.indexOf("function requirePro()"))
    .replace(/LICENSE_PUBLIC_KEY = "[^"]*"/, `LICENSE_PUBLIC_KEY = "${publicKey}"`) + "\nkeyKind",
  vm.createContext({ crypto, TextEncoder, atob, Uint8Array }));
const keyKind = checkCode(publicHalf(signingKey));

const order = (more = {}) => ({ id: ORDER, livemode: true, status: "complete", payment_status: "paid", payment_link: LINK, ...more });
const stripe = (body, status = 200) => async (url, options) => {
  // The key may read orders and nothing else: asked for more, such as ?expand[]=payment_link, Stripe refuses everything.
  assert.match(url, /^https:\/\/api\.stripe\.com\/v1\/checkout\/sessions\/cs_live_[A-Za-z0-9]+$/);
  assert.equal(options.headers.authorization, "Bearer secret");
  return new Response(JSON.stringify(body), { status });
};
const ask = (body, status, session = ORDER) => keysFor(session, { stripeKey: "secret", signingKey, fetch: stripe(body, status), pause: 0 });

test("a paid order gets one key, always the same, that FastChrome accepts", async () => {
  const [status, { plan, keys }] = await ask(order());
  assert.deepEqual([status, plan, keys.length], [200, "FAST", 1]);
  assert.equal(await keyKind(keys[0]), "signed");
  assert.deepEqual((await ask(order()))[1].keys, keys);
  assert.equal((await ask(order({ payment_status: "no_payment_required" })))[0], 200);
});

test("All-Access and Team orders get keys that open FastChrome", async () => {
  for (const [payment_link, plan, seats] of [["plink_1UptnZJkk5ziIAS5Tv7mL99Z", "ALL", 1], ["plink_1UptncJkk5ziIAS53Rvf7f7U", "TEAM", 10]]) {
    const [status, answer] = await ask(order({ payment_link }));
    assert.deepEqual([status, answer.plan, new Set(answer.keys).size], [200, plan, seats]);
    for (const key of answer.keys) assert.equal(await keyKind(key), "signed");
  }
});

test("Stripe having a bad moment is asked once more", async () => {
  const flaky = (...answers) => async (...args) => {
    const next = answers.shift();
    if (!next) throw new TypeError("no connection");
    return stripe(...next)(...args);
  };
  const settings = (fetch) => ({ stripeKey: "secret", signingKey, fetch, pause: 0 });
  assert.equal((await keysFor(ORDER, settings(flaky([{}, 429], [order()]))))[0], 200);
  assert.equal((await keysFor(ORDER, settings(flaky(null, [order()]))))[0], 200);
  assert.equal((await keysFor(ORDER, settings(flaky([{}, 500], [{}, 500], [order()]))))[0], 503);
});

test("a crowd waits its turn at Stripe, and everyone is served", async () => {
  let now = 0, most = 0;
  const slow = async (...args) => {
    most = Math.max(most, now += 1);
    await new Promise((r) => setTimeout(r, 2));
    now -= 1;
    return stripe(order())(...args);
  };
  const all = await Promise.all(Array.from({ length: 80 }, () => keysFor(ORDER, { stripeKey: "secret", signingKey, fetch: slow })));
  assert.ok(all.every(([status]) => status === 200));
  assert.equal(most, 4);
});

test("one caller cannot take the server for themselves", () => {
  let time = 60_000;
  const allowed = limiter(3, () => time);
  assert.deepEqual([1, 2, 3, 4].map(() => allowed("a")), [true, true, true, false]);
  assert.equal(allowed("b"), true);
  time += 60_000;
  assert.equal(allowed("a"), true);
});

test("no payment, no key", async () => {
  for (const [body, status, wanted] of [
    [order({ status: "open", payment_status: "unpaid" }), 200, 402],
    [order({ status: "expired" }), 200, 402],
    [order({ payment_status: "unpaid" }), 200, 402],
    [order({ livemode: false }), 200, 404],
    [order({ id: "cs_live_someoneElsesOrder12345" }), 200, 404],
    [order({ payment_link: null }), 200, 404],
    [order({ payment_link: "plink_1UpthaJkk5ziIAS5Y4ZPfPDJ" }), 200, 404],
    [order({ payment_link: "constructor" }), 200, 404],
    [{ error: {} }, 404, 404],
    [{ error: {} }, 401, 503],
    [{ error: {} }, 500, 503],
  ]) {
    const [got, answer] = await ask(body, status);
    assert.equal(got, wanted, JSON.stringify(body));
    assert.equal(answer.keys, undefined);
  }
});

test("only live order numbers reach Stripe", async () => {
  const never = () => assert.fail("asked Stripe");
  for (const s of ["", null, 7, {}, "abc", "cs_test_a1B2c3D4e5F6g7H8i9J0", ORDER + "/../../customers", ORDER + "?x", ORDER + "\n", "cs_live_" + "a".repeat(500)])
    assert.equal((await keysFor(s, { stripeKey: "secret", signingKey, fetch: never }))[0], 400, String(s));
});

test("keys cannot be made or changed without the server's half", async () => {
  const good = makeKey(signingKey, "FAST", ORDER);
  const [, , body] = good.split("-");
  const stranger = makeKey(loadPrivateKey(der()), "FAST", ORDER);
  for (const bad of [stranger, good.slice(0, -2), good + "A", `NEXTUP-ALL-${body}`, `NEXTUP-LENS-${body}`, "NEXTUP-FAST-" + "A".repeat(119), "NEXTUP-FAST-" + encode(new Uint8Array(74)), "", "NEXTUP-FAST-"])
    assert.equal(await keyKind(bad), null, bad);
  for (let i = 0; i < 118; i += 1) { // the last character holds spare bits
    const changed = body.slice(0, i) + (body[i] === "A" ? "B" : "A") + body.slice(i + 1);
    assert.equal(await keyKind(`NEXTUP-FAST-${changed}`), null, `character ${i}`);
  }
});

test("a key survives being copied, mailed and typed", async () => {
  const good = makeKey(signingKey, "FAST", ORDER);
  for (const text of [` ${good}\n`, good.toLowerCase(), good.replaceAll("-", "\u2013"), good.replace(/(.{40})/g, "$1\r\n  ")])
    assert.equal(await keyKind(text), "signed");
  for (const plan of ["ALL", "TEAM"]) assert.equal(await keyKind(makeKey(signingKey, plan, ORDER, 9)), "signed");
});

test("keys made with the public formula are told apart", async () => {
  assert.equal(await keyKind("FCPRO-TVWV-DC5J-DANC"), "old");
  assert.equal(await keyKind("FCPRO-TVWV-DC5J-DANA"), null);
});

test("over the network", async (t) => {
  t.mock.method(console, "error", () => {});
  const server = app({ stripeKey: "secret", signingKey, fetch: stripe(order()) }).listen(0, "127.0.0.1");
  t.after(() => server.close());
  await new Promise((r) => server.once("listening", r));
  const call = (init) => fetch(`http://127.0.0.1:${server.address().port}/`, init);
  const page = "https://faalbane.github.io";
  const good = await call({ method: "POST", headers: { origin: page }, body: JSON.stringify({ session: ORDER }) });
  assert.equal(good.headers.get("access-control-allow-origin"), page);
  assert.equal(good.headers.get("cache-control"), "no-store");
  assert.equal(await keyKind((await good.json()).keys[0]), "signed");
  const asked = await call({ method: "OPTIONS", headers: { origin: page } });
  assert.deepEqual([asked.status, asked.headers.get("access-control-allow-headers")], [204, "content-type"]);
  assert.equal((await call({ method: "OPTIONS", headers: { origin: "https://evil.example" } })).headers.get("access-control-allow-origin"), null);
  assert.equal((await call()).status, 405);
  assert.equal((await call({ method: "POST", body: "not json" })).status, 400);
  assert.equal((await call({ method: "POST", body: "null" })).status, 400);
  assert.equal((await call({ method: "POST", body: "x".repeat(5000) })).status, 413);
  const from = (i) => call({ method: "POST", headers: { "x-forwarded-for": `10.0.0.${i}, 203.0.113.7` }, body: "null" });
  const many = await Promise.all(Array.from({ length: 21 }, (_, i) => from(i)));
  assert.equal(many.filter((r) => r.status === 429).length, 1, "claiming other addresses does not help");
});

test("the app has the public half of the real key", () => {
  assert.match(source, /^const LICENSE_PUBLIC_KEY = "[A-Za-z0-9+/]{43}=";$/m, "run server/keys/deploy.sh");
});
