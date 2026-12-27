// License keys: NEXTUP-<PLAN>-<id and signature>. Whoever holds the private key can make them, and
// the apps check them offline with the public key. The formula is no secret.
import { createHash, createPrivateKey, createPublicKey, sign } from "node:crypto";

// 32 letters and digits that are hard to mix up, 5 bits each.
const ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";

export function encode(bytes) {
  let out = "", bits = 0, value = 0;
  for (const b of bytes) {
    value = (value << 8) | b;
    for (bits += 8; bits >= 5; bits -= 5) out += ALPHABET[(value >>> (bits - 5)) & 31];
    value &= (1 << bits) - 1;
  }
  return bits ? out + ALPHABET[(value << (5 - bits)) & 31] : out;
}

export const loadPrivateKey = (base64) => createPrivateKey({ key: Buffer.from(base64, "base64"), format: "der", type: "pkcs8" });

/** What goes into the apps: the 32 bytes of the public key, in base64. */
export const publicHalf = (privateKey) =>
  createPublicKey(privateKey).export({ format: "der", type: "spki" }).subarray(-32).toString("base64");

/** The same order always gives the same key, so a buyer who comes back sees theirs again. */
export function makeKey(privateKey, plan, order, seat = 0) {
  const id = createHash("sha256").update(`${plan}:${order}:${seat}`).digest().subarray(0, 10);
  const message = Buffer.concat([Buffer.from(`NextUp license 2:${plan}:`), id]);
  return `NEXTUP-${plan}-${encode(id)}${encode(sign(null, message, privateKey))}`;
}
