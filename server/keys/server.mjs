// Gives buyers their license key after asking Stripe whether they paid.
//   POST / {"session": "cs_live_..."}  ->  {"plan": "FAST", "keys": ["NEXTUP-FAST-..."]}
// It stores nothing and never logs an order number or a key.
import { createServer } from "node:http";
import { pathToFileURL } from "node:url";
import { loadPrivateKey, makeKey } from "./keys.mjs";

/** What each Stripe payment link sells. An order names its link by this number, not by its address. */
const LINKS = {
  plink_1UpVZrJkk5ziIAS5KZOPsI7X: { plan: "FAST", seats: 1 }, // buy.stripe.com/cNi9AU0aMcVBe3lgsi4Rq0O
};
const PAGES = ["https://faalbane.github.io"];
const SESSION = /^cs_live_[A-Za-z0-9]{20,200}$/;
const PAID = ["paid", "no_payment_required"]; // the second one is a 100% promotion code

export async function keysFor(session, { stripeKey, signingKey, fetch = globalThis.fetch }) {
  if (typeof session !== "string" || !SESSION.test(session)) return [400, { error: "not_an_order" }];
  let reply;
  try {
    reply = await fetch(`https://api.stripe.com/v1/checkout/sessions/${session}`, {
      headers: { authorization: `Bearer ${stripeKey}` },
      signal: AbortSignal.timeout(10_000),
    });
  } catch {
    return [503, { error: "try_again" }];
  }
  if (reply.status === 404) return [404, { error: "unknown_order" }];
  if (!reply.ok) {
    console.error(`Stripe answered ${reply.status}`);
    return [503, { error: "try_again" }];
  }
  const order = await reply.json();
  if (order.id !== session || order.livemode !== true) return [404, { error: "unknown_order" }];
  if (order.status !== "complete" || !PAID.includes(order.payment_status)) return [402, { error: "not_paid" }];
  const link = order.payment_link ?? "";
  if (!Object.hasOwn(LINKS, link)) return [404, { error: "other_product" }];
  const { plan, seats } = LINKS[link];
  return [200, { plan, keys: Array.from({ length: seats }, (_, seat) => makeKey(signingKey, plan, session, seat)) }];
}

export const app = (settings) => createServer(async (request, response) => {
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
