// The owner's keys as the screens need them: the published key set (12 section 9), what this
// device holds (js/keystore.js), and the next key set to sign (20 sections 7 and 11).
import { getKeys } from "./keystore.js";
import { readKeySet, keySetPayload, signKeySet } from "./keys.js";
import { stamp, seconds } from "./jose.js";
import { HostError } from "./api.js";

const DAY = 86400;
const HOST_DAYS = 365;

// { res, set, rec, inSet, hasRoot } or null when the host has no keys link (level 1).
export async function myKeys(ctx) {
  let res;
  try {
    res = await ctx.list("keys");
  } catch (e) {
    if (e instanceof HostError && e.status === 404) return null;
    throw e;
  }
  const set = res.jws ? await readKeySet(res.jws) : null;
  const rec = await getKeys(ctx.host.acct.id);
  const inSet = !!(rec && set && set.devices.some((d) => d.kid === rec.device.kid));
  const hasRoot = !!(rec?.root && (!set || rec.root.kid === res["root-kid"]));
  return { res, set, rec, inSet, hasRoot };
}

// A device as the key set lists it.
export function listed(dev) {
  return { kid: dev.kid, name: dev.name, sign: dev.signPublic, seal: dev.sealPublic, added: dev.added };
}

// The hosts to list: those still in force, with this account's host key for a year when it is
// missing or ends within 30 days. At most 4: the oldest others go first.
function hostsFor(res, current) {
  const now = Date.now() / 1000;
  let hosts = (current || []).filter((x) => seconds(x.until) > now);
  const mine = hosts.find((x) => x.kid === res["host-kid"]);
  if (!mine || seconds(mine.until) < now + 30 * DAY || !mine.may.includes("peer-requests")) {
    hosts = hosts.filter((x) => x.kid !== res["host-kid"]);
    hosts.push({ kid: res["host-kid"], key: res["host-key"], may: ["peer-requests", "card"], until: stamp(now + HOST_DAYS * DAY) });
  }
  while (hosts.length > 4) hosts.splice(hosts.findIndex((x) => x.kid !== res["host-kid"]), 1);
  return hosts;
}

// The next key set, signed by the root: seq one higher, `add` listed, `revoke` dropped and named.
export async function nextKeySet(res, set, root, { add = null, revoke = [] } = {}) {
  const gone = new Set(revoke);
  const devices = (set?.devices || []).filter((d) => !gone.has(d.kid));
  if (add) devices.push(listed(add));
  if (devices.length > 16) throw new Error("16 devices at most");
  const revoked = [...(set?.revoked || []), ...revoke.filter((k) => !(set?.revoked || []).includes(k))].slice(-32);
  const payload = keySetPayload({
    root: root.publicB64, seq: (set?.seq || 0) + 1, devices, hosts: hostsFor(res, set?.hosts), revoked,
  });
  return signKeySet(root.privateKey, root.kid, payload);
}

export async function publish(ctx, res, jws, newRoot = false) {
  const r = await ctx.host.act(res.actions.publish, newRoot ? { jws, "new-root": true } : { jws });
  return r.data;
}

export function deviceName() {
  const ua = navigator.userAgent;
  const os = /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iPhone" : /Mac OS/.test(ua) ? "Mac"
    : /Windows/.test(ua) ? "Windows" : /Linux/.test(ua) ? "Linux" : "device";
  const app = /Firefox\//.test(ua) ? "Firefox" : /Edg\//.test(ua) ? "Edge" : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "Browser";
  return `${app} on ${os}`;
}

// A kid, short enough for a row: its first 12 characters after "sha256:".
export const shortKid = (kid) => (kid || "").replace(/^sha256:/, "").slice(0, 12);
