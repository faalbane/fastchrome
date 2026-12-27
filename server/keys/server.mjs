// Gives buyers their license key after asking Stripe whether they paid.
//   POST / {"session": "cs_live_..."}  ->  {"plan": "FAST", "keys": ["NEXTUP-FAST-..."]}
// It stores nothing and never logs an order number or a key.
import { createServer } from "node:http";
import { pathToFileURL } from "node:url";
import { loadPrivateKey, makeKey } from "./keys.mjs";

/** What each Stripe payment link sells. An order names its link by this number, not by its address. */
const LINKS = {
  plink_1UpVZrJkk5ziIAS5KZOPsI7X: { plan: "FAST", seats: 1 }, // FastChrome Pro
  plink_1UptnZJkk5ziIAS5Tv7mL99Z: { plan: "ALL", seats: 1 }, // NextUp All-Access, which includes FastChrome Pro
  plink_1UptncJkk5ziIAS53Rvf7f7U: { plan: "TEAM", seats: 10 },
};
const PAGES = ["https://faalbane.github.io"];
const SESSION = /^cs_live_[A-Za-z0-9]{20,200}$/;
const PAID = ["paid", "no_payment_required"]; // the second one is a 100% promotion code

// Stripe allows an account about 100 requests a second, and other products share it. At 4 at a time and
// a quarter of a second each, the 5 servers of deploy.sh stay below that whatever happens.
const AT_ONCE = 4;
let asking = 0;
const queue = [];
async function inTurn(work) {
  if (asking >= AT_ONCE) await new Promise((next) => queue.push(next));
  else asking += 1;
  try { return await work(); } finally {
    const next = queue.shift();
    if (next) next(); else asking -= 1;
  }
}

const wait = (ms) => new Promise((done) => setTimeout(done, ms));

/** The order as Stripe knows it, or the status code of its refusal. Tries twice. */
async function askStripe(session, { stripeKey, fetch, pause }) {
  for (let last = false; ; last = true) {
    let status = 0;
    try {
      const reply = await fetch(`https://api.stripe.com/v1/checkout/sessions/${session}`, {
        headers: { authorization: `Bearer ${stripeKey}` },
        signal: AbortSignal.timeout(8_000),
      });
      if (reply.ok) return await reply.json();
      status = reply.status;
    } catch { /* no answer: worth another try */ }
    if (last || (status && status !== 429 && status < 500)) return status;
    await wait(pause * (1 + Math.random()));
  }
}

/** A refunded order still gets its key: apps check keys offline, so a key that was handed out works anyway. */
export async function keysFor(session, { stripeKey, signingKey, fetch = globalThis.fetch, pause = 300 }) {
  if (typeof session !== "string" || !SESSION.test(session)) return [400, { error: "not_an_order" }];
  const order = await inTurn(() => askStripe(session, { stripeKey, fetch, pause }));
  if (order === 404) return [404, { error: "unknown_order" }];
  if (typeof order === "number") {
    console.error(`Stripe answered ${order || "nothing"}`);
    return [503, { error: "try_again" }];
  }
  if (order.id !== session || order.livemode !== true) return [404, { error: "unknown_order" }];
  if (order.status !== "complete" || !PAID.includes(order.payment_status)) return [402, { error: "not_paid" }];
  const link = order.payment_link ?? "";
  if (!Object.hasOwn(LINKS, link)) return [404, { error: "other_product" }];
  const { plan, seats } = LINKS[link];
  return [200, { plan, keys: Array.from({ length: seats }, (_, seat) => makeKey(signingKey, plan, session, seat)) }];
}

/** Says no to a caller after 20 questions in a minute. Forgets everyone each minute. */
export function limiter(most = 20, now = Date.now) {
  let minute = 0, seen = new Map();
  return (caller) => {
    const current = Math.floor(now() / 60_000);
    if (current !== minute) [minute, seen] = [current, new Map()];
    const count = (seen.get(caller) ?? 0) + 1;
    seen.set(caller, count);
    return count <= most;
  };
}

export const app = (settings, allowed = limiter()) => createServer(async (request, response) => {
  const answer = (status, body) => {
    const page = request.headers.origin;
    response.writeHead(status, {
      "content-type": "application/json",
      "cache-control": "no-store",
      vary: "origin",
      ...(PAGES.includes(page) && { "access-control-allow-origin": page, "access-control-allow-headers": "content-type" }),
    });
    response.end(body && JSON.stringify(body));
  };
  try {
    if (request.method === "OPTIONS") return answer(204);
    if (request.method !== "POST") return answer(405, { error: "post_only" });
    // Google adds the caller's address at the end. What comes before it is whatever the caller claims.
    const caller = request.headers["x-forwarded-for"]?.split(",").at(-1).trim() ?? request.socket.remoteAddress;
    if (!allowed(caller)) return answer(429, { error: "try_again" });
    let text = "";
    for await (const part of request) if ((text += part).length > 1000) return answer(413, { error: "too_long" });
    let session;
    try { session = JSON.parse(text)?.session; } catch { /* not JSON: no order */ }
    answer(...await keysFor(session, settings));
  } catch (error) {
    console.error(error.name);
    if (!response.headersSent) answer(500, { error: "try_again" });
  }
});

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) {
  const { STRIPE_API_KEY, LICENSE_SIGNING_KEY, PORT = "8080" } = process.env;
  if (!STRIPE_API_KEY || !LICENSE_SIGNING_KEY) throw new Error("STRIPE_API_KEY and LICENSE_SIGNING_KEY must be set");
  app({ stripeKey: STRIPE_API_KEY.trim(), signingKey: loadPrivateKey(LICENSE_SIGNING_KEY) }).listen(Number(PORT));
}
