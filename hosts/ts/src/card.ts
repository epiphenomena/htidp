// Cards (11): building one from entries, checking one from elsewhere, and the short texts made
// from them (option labels, the summary line of a connection).

import { collapse, cpLen, cpSlice } from "./util.ts";

export type Json = null | boolean | number | string | Json[] | { [k: string]: Json };
export type Card = { type: string[]; properties: Record<string, Json[]> };

export const ADR_PARTS = ["street-address", "locality", "region", "postal-code", "country-name"] as const;

export interface Entry {
  id: string;
  property: string;
  value: string | Record<string, string>;
  label?: string;
}

export function adrText(parts: Record<string, string>): string {
  return ADR_PARTS.filter((p) => parts[p]).map((p) => parts[p]).join(", ");
}

/** One entry as one value of a card property (11, sections 3 and 4). */
export function entryItem(e: Entry): Json {
  let v: Json;
  let plain: string;
  if (e.property === "adr" && typeof e.value === "object") {
    const props: Record<string, Json[]> = {};
    for (const p of ADR_PARTS) if (e.value[p]) props[p] = [e.value[p]];
    plain = adrText(e.value);
    v = { type: ["h-adr"], properties: props, value: plain };
  } else {
    plain = typeof e.value === "string" ? e.value : adrText(e.value);
    v = plain;
  }
  if (!e.label) return v;
  return { type: ["h-x-labeled"], properties: { label: [e.label], value: [v] }, value: plain };
}

/** 11, section 6: the card a side or invite shows. `ids` is the set chosen; order is the card's. */
export function buildCard(entries: Entry[], ids: Set<string>, fallbackName: string): Card {
  const properties: Record<string, Json[]> = {};
  for (const e of entries) {
    if (!ids.has(e.id)) continue;
    (properties[e.property] ??= []).push(entryItem(e));
  }
  if (!properties.name) properties.name = [fallbackName];
  // name first, the rest in the order they first appear
  const ordered: Record<string, Json[]> = { name: properties.name };
  for (const [k, v] of Object.entries(properties)) if (k !== "name") ordered[k] = v;
  return { type: ["h-card"], properties: ordered };
}

export function chosenIds(viewEntries: string[], also: string[], except: string[]): Set<string> {
  const s = new Set([...viewEntries, ...also]);
  for (const x of except) s.delete(x);
  return s;
}

/** The label of an entry as an option (12, section 2). */
export function optionLabel(e: Entry): string {
  const v = typeof e.value === "string" ? e.value : adrText(e.value);
  const head = e.label ? `${e.property} (${e.label})` : e.property;
  let s = collapse(`${head}: ${v}`);
  if (cpLen(s) > 200) s = cpSlice(s, 200).trim();
  return s;
}

/** The plain text of one card value: a string, a nested item, or a photo object. */
export function plainValue(v: Json): string {
  if (typeof v === "string") return v;
  if (v && typeof v === "object" && !Array.isArray(v)) {
    if (typeof v.value === "string") return v.value;
    const props = v.properties;
    if (props && typeof props === "object" && !Array.isArray(props)) {
      const inner = (props as Record<string, Json>).value;
      if (Array.isArray(inner) && inner.length) return plainValue(inner[0]);
      const parts: string[] = [];
      for (const p of ADR_PARTS) {
        const pv = (props as Record<string, Json>)[p];
        if (Array.isArray(pv) && typeof pv[0] === "string") parts.push(pv[0]);
      }
      if (parts.length) return parts.join(", ");
    }
  }
  return "";
}

function isItem(v: Json): v is { [k: string]: Json } {
  return !!v && typeof v === "object" && !Array.isArray(v);
}

function countAndCheck(props: Json, depth: number, tally: { n: number }): string | null {
  if (!isItem(props)) return "properties must be an object";
  for (const [k, list] of Object.entries(props)) {
    if (!Array.isArray(list) || list.length === 0) return `property ${k} must be a list with items`;
    for (const item of list) {
      tally.n++;
      if (typeof item === "string") {
        if (cpLen(item) > 1024) return `a value of ${k} is longer than 1,024 characters`;
      } else if (isItem(item)) {
        if (Array.isArray(item.type)) {
          if (depth > 3) return "nested too deep";
          const err = countAndCheck(item.properties ?? null, depth + 1, tally);
          if (err) return err;
        } else if (k === "photo" && typeof item.value === "string") {
          if (cpLen(item.value) > 1024) return "a photo URL is too long";
        } else {
          return `a value of ${k} is not a string or an item`;
        }
      } else {
        return `a value of ${k} is not a string or an item`;
      }
    }
  }
  return null;
}

/** 11, section 1, and its limits. Returns a reason, or null when the card is good. */
export function cardError(c: Json, needName = true): string | null {
  if (!isItem(c)) return "a card must be an object";
  if (!Array.isArray(c.type) || !c.type.includes("h-card")) return "type must hold h-card";
  const props = c.properties;
  const tally = { n: 0 };
  const err = countAndCheck(props ?? null, 0, tally);
  if (err) return err;
  if (tally.n > 100) return "a card holds at most 100 values";
  if (needName) {
    const name = (props as Record<string, Json>).name;
    if (!Array.isArray(name) || name.length === 0) return "a card needs a name";
  }
  if (new TextEncoder().encode(JSON.stringify(c)).length > 16384) return "the card is larger than 16 KiB";
  return null;
}

function firstPlain(card: Card, prop: string): string {
  const list = card.properties[prop];
  if (!list) return "";
  for (const v of list) {
    const s = collapse(plainValue(v));
    if (s) return s;
  }
  return "";
}

/** The summary line of 12, section 7: organisation, first phone, first email, else the note. */
export function summaryLine(card: Card | null, note: string | null): string | null {
  let parts: string[] = [];
  if (card) parts = ["org", "tel", "email"].map((p) => firstPlain(card, p)).filter(Boolean);
  let s = parts.join(" · ");
  if (!s && note) s = collapse(note);
  if (!s) return null;
  if (cpLen(s) > 120) s = cpSlice(s, 119).trimEnd() + "…";
  return s;
}

export function firstHttpsPhoto(card: Card | null): string | null {
  const list = card?.properties.photo;
  if (!list || !list.length) return null;
  const v = plainValue(list[0]);
  return /^https:\/\//i.test(v) ? v : null;
}
