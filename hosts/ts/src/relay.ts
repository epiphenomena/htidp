// The owner's ice-servers resource (40 §9): an account's relay servers and their credentials, kept
// and given again until half their life is gone (decision 222), so that the JSON and HTML forms
// read close together say the same thing.

import type { IceServer } from "./calls.ts";
import { TURN_TTL, cloudflareServers, newTurnId, turnCredential } from "./calls.ts";
import { Res } from "./html.ts";
import type { H } from "./jobs.ts";
import { U } from "./model.ts";
import type { AccountRow, Env } from "./store.ts";
import { one, run } from "./store.ts";
import { clock, now, sha256 } from "./util.ts";

const REUSE = (TURN_TTL / 2) * 1000; // ms

interface Relay {
  stun: string[];
  turn: string[];
  secret: string;
  cfKey: string;
  cfToken: string;
}

interface Held {
  mark: string;
  made: number; // ms
  servers: IceServer[];
  expires: number | null; // Unix seconds
}

const words = (s: string | undefined) => (s ?? "").split(/\s+/).filter(Boolean);

export function relayOf(env: Env): Relay {
  return {
    stun: words(env.HTIDP_STUN_URLS), turn: words(env.HTIDP_TURN_URLS), secret: env.HTIDP_TURN_SECRET ?? "",
    cfKey: env.HTIDP_CF_TURN_KEY_ID ?? "", cfToken: env.HTIDP_CF_TURN_TOKEN ?? "",
  };
}

/** What the relay settings are, so that a change of them is not hidden by a stored list. */
async function configMark(r: Relay): Promise<string> {
  const d = await sha256(JSON.stringify([r.stun, r.turn, r.secret, r.cfKey, r.cfToken]));
  return [...d.slice(0, 8)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function turnId(h: H, a: AccountRow): Promise<string> {
  if (a.turn_id) return a.turn_id;
  await run(h.db, "update accounts set turn_id = ? where name = ? and turn_id is null", newTurnId(), a.name);
  const row = await one<{ turn_id: string }>(h.db, "select turn_id from accounts where name = ?", a.name);
  return row!.turn_id;
}

/** The servers, and when their credentials expire (Unix seconds) or null. */
export async function iceServers(
  h: H, r: Relay, a: AccountRow, fetchFn?: (url: string, init: RequestInit) => Promise<Response>,
): Promise<[IceServer[], number | null]> {
  const at = clock();
  const mark = await configMark(r);
  const held = a.ice ? (JSON.parse(a.ice) as Held) : null;
  if (held && held.mark === mark && at < held.made + REUSE) return [held.servers, held.expires];
  const servers: IceServer[] = [];
  let expires: number | null = null;
  let complete = true;
  if (r.stun.length) servers.push({ urls: [...r.stun] });
  if (r.turn.length && r.secret) {
    const [username, credential, until] = await turnCredential(r.secret, await turnId(h, a), at / 1000);
    servers.push({ urls: [...r.turn], username, credential });
    expires = until;
  }
  if (r.cfKey && r.cfToken) {
    const got = await cloudflareServers(r.cfKey, r.cfToken, fetchFn);
    if (got === null) complete = false;
    else if (got.length) {
      servers.push(...got);
      if (got.some((s) => s.username !== undefined)) {
        const until = Math.floor(at / 1000) + TURN_TTL;
        expires = expires === null ? until : Math.min(expires, until);
      }
    }
  }
  if (complete) {
    const keep: Held = { mark, made: at, servers, expires };
    await run(h.db, "update accounts set ice = ? where name = ?", JSON.stringify(keep), a.name);
  }
  return [servers, expires];
}

/** 40 §9: the owner's ice-servers, `owner-ice-servers`. Sent no-store (decision 223). */
export async function iceServersRes(h: H, env: Env, ob: string, a: AccountRow): Promise<Res> {
  const [servers, expires] = await iceServers(h, relayOf(env), a);
  const members: Record<string, unknown> = { "ice-servers": servers };
  if (expires !== null) members.expires = now(expires * 1000);
  return new Res("owner-ice-servers", members, { self: U.iceServers(ob), owner: U.owner(ob) }, {}, "Relay servers");
}
