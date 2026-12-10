// Runs the client's crypto module against every file in spec/vectors/. vectors.py serves the
// repository root and opens vectors.html in Chromium; the results land in window.RESULTS.

import { Refused, hex, toHex, b64u, unb64u, utf8, sha256, kidOf, edFromSeed, xFromPrivate, makeJws, stamp } from "../js/jose.js";
import {
  wordlist, WORDLIST_SHA256, phraseOf, entropyOf, rootSeedOf, rootOf, readKeySet, seqOutcome, safetyNumber,
  contentDigest, signatureBase, checkChain, readOrgFile, splitChains, readSigned, verifyBundle, issueVouch, readVouch,
  signDocument, makeBundle, complete,
} from "../js/keys.js";
import {
  schedule, x25519, aesSeal, aesOpen, hpkeOpen, hpkeSeal, openSealed, seal, HEAD, SEAL_INFO,
  FILE_AAD, newId, sealFile, sealMessage, openMessage,
} from "../js/seal.js";
import { decryptPush, decryptPushB64 } from "../js/webpush.js";
import { openLevel4, decide, glareWinner, lostTo, notTaken, FrameReader, chunks, LABEL, FRESH, RING_FOR } from "../js/signal.js";

const results = [];
const out = document.getElementById("out");
function record(name, ok, detail = "") {
  results.push({ name, ok, detail });
  const li = document.createElement("li");
  li.textContent = `${ok ? "ok  " : "FAIL"} ${name}${detail ? " - " + detail : ""}`;
  li.className = ok ? "ok" : "fail";
  out.append(li);
}
const same = (name, got, want) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  record(name, ok, ok ? "" : `got ${JSON.stringify(got).slice(0, 160)}, want ${JSON.stringify(want).slice(0, 160)}`);
  return ok;
};
async function refused(name, reason, run) {
  try {
    await run();
    record(name, false, `accepted; want ${reason}`);
  } catch (e) {
    if (!(e instanceof Refused)) return record(name, false, `threw ${e}`);
    same(`${name}: refused ${reason}`, e.reason, reason);
  }
}
async function accepted(name, run, want) {
  let got;
  try {
    got = await run();
  } catch (e) {
    return record(name, false, `refused: ${e.message}`);
  }
  const picked = Object.fromEntries(Object.keys(want).map((k) => [k, got[k]]));
  same(name, picked, want);
}
const load = async (n) => (await fetch(`../../spec/vectors/${n}`)).json();
const pick = (cases, n) => cases.find((c) => c.name === n);
const dec = (s) => new TextDecoder().decode(unb64u(s));

async function run() {
  // The word list and phrases.
  const words = await wordlist();
  same("bip39-english.txt: 2048 words, unique in four letters", [words.length, new Set(words.map((w) => w.slice(0, 4))).size], [2048, 2048]);
  const phrase = await load("phrase.json");
  same("phrase.json wordlist-sha256", phrase["wordlist-sha256"], WORDLIST_SHA256);
  for (const c of phrase.cases) {
    const entropy = hex(c.entropy);
    const seed = await rootSeedOf(entropy);
    const root = await edFromSeed(seed);
    const r = await rootOf(entropy);
    same(`phrase.json ${c.name}`, [
      toHex((await sha256(entropy)).slice(0, 1)), await phraseOf(entropy), toHex(await entropyOf(c.phrase)), toHex(seed),
      b64u(root.public), await kidOf(root.public), r.kid, r.privateKey.extractable,
    ], [c.checksum, c.phrase, c.entropy, c["root-seed"], c.root, c.kid, c.kid, false]);
  }
  {
    let one = 0;
    const long = words.filter((w) => w.length >= 4);
    for (const w of long) if ((await complete(w.slice(0, 4))).length === 1) one += 1;
    same("completion: four letters name one word", [one, (await complete("act"))[0]], [long.length, "act"]);
  }
  for (const c of (await load("phrase-refused.json")).cases) await refused(`phrase-refused.json ${c.name}`, c.reason, () => entropyOf(c.phrase));

  // Key sets.
  const ks = await load("key-set.json");
  const inp = ks.inputs;
  const made = new Set();
  for (const g of ["devices", "bob-devices"]) {
    for (const d of Object.values(inp[g])) {
      made.add(b64u((await edFromSeed(hex(d["sign-seed"]))).public));
      made.add(b64u((await xFromPrivate(hex(d["seal-private"]))).public));
    }
  }
  for (const h of ["host-key-seed", "bob-host-key-seed"]) made.add(b64u((await edFromSeed(hex(inp[h]))).public));
  const sets = {};
  for (const c of ks.cases) {
    let p;
    try { p = await readKeySet(c.jws); } catch (e) { record(`key-set.json ${c.name}`, false, e.message); continue; }
    sets[c.name] = p;
    const parts = c.jws.split(".");
    const rootSeed = hex(c.name.startsWith("bob") ? inp["bob-root-seed"] : inp["alice-root-seed"]);
    const root = await edFromSeed(rootSeed);
    const again = await makeJws(root.privateKey, await kidOf(root.public), c.payload);
    const listed = [...p.devices.flatMap((d) => [d.sign, d.seal]), ...p.hosts.map((h) => h.key)];
    same(`key-set.json ${c.name}: read, exact, signed again, keys from the inputs`, [
      dec(parts[0]), dec(parts[1]), `${parts[0]}.${parts[1]}`, parts[2], again, listed.filter((k) => !made.has(k)),
    ], [c.header, c.payload, c["signing-input"], c.signature, c.jws, []]);
  }
  for (const c of (await load("key-set-refused.json")).cases) await refused(`key-set-refused.json ${c.name}`, c.reason, () => readKeySet(c.jws));
  for (const c of (await load("seq.json")).cases) same(`seq.json ${c.name}`, await seqOutcome(c.held, c.offered), c.outcome);

  // Signed requests and responses: the base, the headers, the signature.
  const hostKey = (keyid, may) => {
    for (const p of Object.values(sets)) for (const h of p.hosts) if (h.kid === keyid && h.may.includes(may)) return h.key;
    return null;
  };
  for (const [file, response] of [["signed-request.json", false], ["signed-response.json", true]]) {
    for (const c of (await load(file)).cases) {
      const body = utf8(c.body);
      let lines;
      if (!response) {
        lines = [['"@method"', c.method], ['"@target-uri"', c["target-uri"]]];
        if (body.length) lines.push(['"content-digest"', await contentDigest(body)]);
      } else {
        lines = [['"@status"', String(c.status)], ['"content-digest"', await contentDigest(body)], ['"@target-uri";req', c["request-target-uri"]]];
      }
      const params = `(${lines.map(([n]) => n).join(" ")});created=${c.created};keyid="${c.keyid}"`;
      const base = signatureBase(lines, params);
      const key = hostKey(c.keyid, response ? "card" : "peer-requests");
      const sig = unb64u(c["signature-b64url"]);
      const { edVerify, b64 } = await import("../js/jose.js");
      const want = { "Signature-Input": "htidp=" + params, Signature: "htidp=:" + b64(sig) + ":" };
      if (body.length) want["Content-Digest"] = await contentDigest(body);
      const got = Object.fromEntries(Object.entries(c.headers).filter(([k]) => k !== "Content-Type"));
      same(`${file} ${c.name}: base, headers, key, signature`, [
        base, JSON.stringify(got, Object.keys(got).sort()), key, await kidOf(unb64u(c.key)),
        key != null && (await edVerify(unb64u(key), utf8(base), sig)),
      ], [c["signature-base"], JSON.stringify(want, Object.keys(want).sort()), c.key, c.keyid, true]);
    }
  }

  // The safety number, both ways round.
  for (const c of (await load("safety-number.json")).cases) {
    const s = await safetyNumber(unb64u(c.a), unb64u(c.b));
    const t = await safetyNumber(unb64u(c.b), unb64u(c.a));
    same(`safety-number.json ${c.name}`, [toHex(s.joined), toHex(s.digest), s.digits, s.shown, t.shown],
      [c.input, c.sha256, c.digits, c.shown, c.shown]);
  }

  // size.json is counted by check.py; here the largest key set the caps allow is built and read.
  const size = await load("size.json");
  {
    const root = await rootOf(new Uint8Array(32).fill(7));
    const wide = "\u{1F600}".repeat(size.caps.name);
    const devices = [];
    for (let i = 0; i < size.caps.devices; i++) {
      const s = await edFromSeed(new Uint8Array(32).fill(i + 1));
      const x = await xFromPrivate(new Uint8Array(32).fill(i + 1));
      devices.push({ kid: await kidOf(s.public), name: wide, sign: b64u(s.public), seal: b64u(x.public), added: "2026-11-29T18:00:00Z" });
    }
    const hosts = [];
    for (let i = 0; i < size.caps.hosts; i++) {
      const s = await edFromSeed(new Uint8Array(32).fill(100 + i));
      hosts.push({ kid: await kidOf(s.public), key: b64u(s.public), may: ["peer-requests", "card"], until: "2027-11-29T18:00:00Z" });
    }
    const revoked = [];
    for (let i = 0; i < size.caps.revoked; i++) revoked.push(await kidOf(new Uint8Array(32).fill(200 + i)));
    const payload = { type: "key-set", root: b64u(root.public), seq: 2 ** 53 - 1, issued: "2026-11-29T18:00:00Z", devices, hosts, revoked };
    const jws = await makeJws(root.privateKey, root.kid, payload);
    let read = false;
    try { read = !!(await readKeySet(jws)); } catch (e) { read = e.message; }
    same("size.json at-the-caps: built, read, and its size", [read, utf8(jws).length], [true, size["at-the-caps"].bytes]);
  }

  // Vouches.
  const vouch = await load("vouch.json");
  const orgs = vouch["org-files"];
  for (const [n, f] of Object.entries(orgs)) {
    try { await readOrgFile(f, f.domain); record(`vouch.json org-files.${n}`, true); } catch (e) { record(`vouch.json org-files.${n}`, false, e.message); }
  }
  for (const c of vouch.cases) await accepted(`vouch.json ${c.name}`, () => checkChain(c.chain, orgs[c["org-file"]], c.now, c.root), c.outcome);
  for (const c of (await load("vouch-refused.json")).cases) {
    await refused(`vouch-refused.json ${c.name}`, c.reason, () => checkChain(c.chain, orgs[c["org-file"]], c.now, c.root));
  }
  {
    const flat = [...vouch.cases[0].chain, ...vouch.cases[1].chain, vouch.cases[1].chain[0]];
    same("split_chains: two chains, a link left over", splitChains(flat, vouch.roots.bob.kid).map((c) => c.length), [1, 3]);
    const acme = await edFromSeed(hex(vouch.inputs["acme-root-seed"]));
    const token = await issueVouch(acme.privateKey, vouch.roots.acme.kid,
      { org: "acme.example", subject: vouch.roots.bob.kid, subjectKey: vouch.roots.bob.key, role: "Support" });
    await accepted("a vouch issued here checks", () => checkChain([token], orgs.acme, new Date().toISOString().slice(0, 19) + "Z", vouch.roots.bob.kid),
      { org: "acme.example", role: "Support" });
    same("an issued vouch is read by readVouch", (await readVouch(token)).p.subject, vouch.roots.bob.kid);
  }

  // Signed documents, statements and bundles.
  const sign = await load("sign.json");
  for (const c of sign.cases) {
    const doc = c.document != null ? utf8(c.document) : null;
    if (c.as === "bundle") {
      await accepted(`sign.json ${c.name}`, () => verifyBundle(c.bundle, doc, c.held, orgs[c["org-file"]], c.now), c.outcome);
      continue;
    }
    const parts = c.jws.split(".");
    const dev = await edFromSeed(hex(sign.inputs[c.name === "document" ? "bob-phone" : "alice-new-phone"]["sign-seed"]));
    const again = await makeJws(dev.privateKey, await kidOf(dev.public), c.payload);
    same(`sign.json ${c.name}: exact and signed again`, [dec(parts[0]), dec(parts[1]), `${parts[0]}.${parts[1]}`, again],
      [c.header, c.payload, c["signing-input"], c.jws]);
    await accepted(`sign.json ${c.name}`, () => readSigned(c.jws, c.as, c.held, doc), c.outcome);
  }
  for (const c of (await load("sign-refused.json")).cases) {
    const doc = c.document != null ? utf8(c.document) : null;
    if (c.as === "bundle") await refused(`sign-refused.json ${c.name}`, c.reason, () => verifyBundle(c.bundle, doc, c.held, orgs.acme, "2026-12-01T12:00:00Z"));
    else await refused(`sign-refused.json ${c.name}`, c.reason, () => readSigned(c.jws, c.as, c.held, doc));
  }
  {
    // Sign a document here with Bob's phone and check the bundle both ways.
    const bob = pick(sign.cases, "document");
    const phone = await edFromSeed(hex(sign.inputs["bob-phone"]["sign-seed"]));
    const device = { kid: await kidOf(phone.public), sign: phone.privateKey };
    const bytes = utf8("a file signed in the browser\n");
    const token = await signDocument(device, vouch.roots.bob.kid, bytes, { name: "note.txt", mediaType: "text/plain", statement: "Mine." });
    const b = makeBundle(token, bob.held, vouch.cases[0].chain);
    await accepted("a bundle made here, held key set", () => verifyBundle(b, bytes, bob.held, orgs.acme, "2026-12-01T12:00:00Z"),
      { result: "verified", device: "Bob's phone", vouches: ["acme.example vouches: Support, until 2027-03-01"] });
    await accepted("a bundle made here, no key set held", () => verifyBundle(b, bytes, null, orgs.acme, "2026-12-01T12:00:00Z"), { result: "root-only" });
    await refused("a bundle made here, one byte changed", "document", () => verifyBundle(b, utf8("a file signed in the browser!"), null, orgs.acme));
  }

  // Sealing: RFC 9180 A.1, then the vectors, then a round trip.
  const sealv = await load("seal.json");
  const a1 = Object.fromEntries(Object.entries(sealv["rfc9180-a1"]).filter(([k]) => k !== "source").map(([k, v]) => [k, hex(v)]));
  {
    const skE = await xFromPrivate(a1.skEm, true);
    const skR = await xFromPrivate(a1.skRm);
    const dh = await x25519(skE.privateKey, a1.pkRm);
    const s = await schedule(dh, a1.pkEm, a1.pkRm, a1.info);
    const eph = { privateKey: skE.privateKey, publicKey: await crypto.subtle.importKey("raw", a1.pkEm, { name: "X25519" }, true, []) };
    const sealed = await hpkeSeal(a1.pkRm, a1.pt, a1.info, a1.aad, eph);
    same("RFC 9180 A.1", [
      toHex(skE.public), toHex(skR.public), toHex(await x25519(skR.privateKey, a1.pkEm)),
      ...["shared_secret", "key_schedule_context", "secret", "key", "base_nonce"].map((k) => toHex(s[k])),
      toHex(await aesSeal(s.key, s.base_nonce, a1.pt, a1.aad)), toHex(sealed.ct),
      toHex(await hpkeOpen(skR.privateKey, a1.pkRm, a1.pkEm, a1.ct, a1.info, a1.aad)),
    ], [
      toHex(a1.pkEm), toHex(a1.pkRm), toHex(dh), ...["shared_secret", "key_schedule_context", "secret", "key", "base_nonce"].map((k) => toHex(a1[k])),
      toHex(a1.ct), toHex(a1.ct), toHex(a1.pt),
    ]);
  }
  same("seal.json head and info", [sealv.head, toHex(utf8(sealv.info))], [HEAD, toHex(SEAL_INFO)]);
  {
    const pt = await aesOpen(hex(sealv.inputs["content-key"]), hex(sealv.inputs.iv), unb64u(sealv.sealed.ct), utf8(HEAD));
    same("seal.json: the content key and iv open ct to the plaintext", pt && new TextDecoder().decode(pt), sealv.plaintext);
  }
  const opener = async (c, s, checkHead = true) => {
    const k = await xFromPrivate(hex(c["seal-private"]));
    return openSealed(s, c.kid, k.privateKey, k.public, c.root, c.held, checkHead);
  };
  for (const c of sealv.cases) await accepted(`seal.json ${c.name}`, () => opener(c, sealv.sealed), c.outcome);
  for (const c of (await load("seal-refused.json")).cases) {
    await refused(`seal-refused.json ${c.name}`, c.reason, () => opener(c, c.sealed));
    if (c.reason === "head") await refused(`seal-refused.json ${c.name} (head check skipped)`, "content", () => opener(c, c.sealed, false));
  }
  {
    // Alice's laptop seals a statement to Bob; Bob's phone and Alice's phone open it.
    const alice1 = pick(ks.cases, "alice-1").jws;
    const bob1 = pick(ks.cases, "bob-1").jws;
    const lap = await edFromSeed(hex(inp.devices.laptop["sign-seed"]));
    const device = { kid: await kidOf(lap.public), sign: lap.privateKey };
    const aliceKid = vouch.roots.alice.kid;
    const bobKid = vouch.roots.bob.kid;
    const s = await seal(device, aliceKid, "Sealed in the browser.", [bobKid], [await readKeySet(bob1), await readKeySet(alice1)]);
    const bobPhone = await xFromPrivate(hex(inp["bob-devices"].phone["seal-private"]));
    const bobPhoneKid = await kidOf((await edFromSeed(hex(inp["bob-devices"].phone["sign-seed"]))).public);
    await accepted("seal then open: Bob's phone", () => openSealed(s, bobPhoneKid, bobPhone.privateKey, bobPhone.public, bobKid, alice1),
      { signer: aliceKid, type: "statement", text: "Sealed in the browser." });
    const alicePhone = await xFromPrivate(hex(inp.devices.phone["seal-private"]));
    const alicePhoneKid = await kidOf((await edFromSeed(hex(inp.devices.phone["sign-seed"]))).public);
    await accepted("seal then open: the sender's own phone", () => openSealed(s, alicePhoneKid, alicePhone.privateKey, alicePhone.public, aliceKid, alice1),
      { signer: aliceKid, text: "Sealed in the browser." });
    await refused("seal then open: Bob's key at Alice's phone's wrap", "open",
      () => openSealed(s, alicePhoneKid, bobPhone.privateKey, bobPhone.public, aliceKid, alice1));
  }

  // Level 3: messages (30) and push (32).
  const msg = await load("message.json");
  same("message.json file-aad", toHex(FILE_AAD), toHex(utf8(msg["file-aad"])));
  const openCase = async (c, held) => {
    const k = await xFromPrivate(hex(c["seal-private"]));
    const post = typeof c.post === "string" ? msg.posts[c.post] : c.post;
    const got = await openMessage(post, c.kid, k.privateKey, k.public, c.root, held, post.file || null);
    if (got.file) got.file = { name: got.file.name, size: got.file.size, bytes: new TextDecoder().decode(got.file.bytes) };
    return got;
  };
  for (const c of msg.cases) {
    // Every case is Bob's message: Alice's devices hold Bob's key set as the peer's, Bob's own
    // devices hold it as their own.
    await accepted(`message.json ${c.name}`, () => openCase(c, msg.held.bob), c.outcome);
  }
  const mref = await load("message-refused.json");
  for (const c of mref.client) {
    await refused(`message-refused.json client ${c.name}`, c.reason, () => openCase(c, msg.held[c.held || "bob"]));
  }
  {
    // A message whose payload is a statement, and a statement read as a message, both refused.
    const c = pick(msg.cases, "text-alice-laptop");
    const k = await xFromPrivate(hex(c["seal-private"]));
    await refused("message.json text read as a statement", "payload",
      () => openSealed(msg.posts.text.sealed, c.kid, k.privateKey, k.public, c.root, msg.held.bob));
  }
  {
    // Seal then open, in the browser: a text and a file from Alice's laptop to Bob.
    const alice1 = pick(ks.cases, "alice-1").jws;
    const bob1 = pick(ks.cases, "bob-1").jws;
    const lap = await edFromSeed(hex(inp.devices.laptop["sign-seed"]));
    const device = { kid: await kidOf(lap.public), sign: lap.privateKey };
    const aliceKid = vouch.roots.alice.kid;
    const bobKid = vouch.roots.bob.kid;
    const sets = [await readKeySet(bob1), await readKeySet(alice1)];
    const bobPhone = await xFromPrivate(hex(inp["bob-devices"].phone["seal-private"]));
    const bobPhoneKid = await kidOf((await edFromSeed(hex(inp["bob-devices"].phone["sign-seed"]))).public);
    const alicePhone = await xFromPrivate(hex(inp.devices.phone["seal-private"]));
    const alicePhoneKid = await kidOf((await edFromSeed(hex(inp.devices.phone["sign-seed"]))).public);

    const id = newId();
    same("a new id is 22 characters of base64url", /^[A-Za-z0-9_-]{22}$/.test(id), true);
    const text = { id, kind: "text", urgency: "interrupt", sealed: await sealMessage(device, aliceKid, bobKid, { id, kind: "text", text: "Sealed in the browser." }, sets) };
    await accepted("message seal then open: text at Bob's phone",
      () => openMessage(text, bobPhoneKid, bobPhone.privateKey, bobPhone.public, bobKid, alice1),
      { signer: aliceKid, id, kind: "text", text: "Sealed in the browser." });
    await accepted("message seal then open: text at the sender's own phone",
      () => openMessage(text, alicePhoneKid, alicePhone.privateKey, alicePhone.public, aliceKid, alice1),
      { signer: aliceKid, id, text: "Sealed in the browser." });
    await refused("message seal then open: Bob's phone holding Bob's own key set for the peer", "device",
      () => openMessage(text, bobPhoneKid, bobPhone.privateKey, bobPhone.public, bobKid, bob1));

    const bytes = new Uint8Array(70000).map((_, i) => (i * 7 + 3) & 0xff);
    const { file, box } = await sealFile(bytes, "data.bin", "application/octet-stream");
    const fid = newId();
    const post = { id: fid, kind: "file", urgency: "digest", file: box,
      sealed: await sealMessage(device, aliceKid, bobKid, { id: fid, kind: "file", text: "The data.", file }, sets) };
    let gotBytes = null;
    await accepted("message seal then open: file at Bob's phone", async () => {
      const g = await openMessage(post, bobPhoneKid, bobPhone.privateKey, bobPhone.public, bobKid, alice1, async () => box);
      gotBytes = g.file.bytes;
      return { kind: g.kind, text: g.text, name: g.file.name, size: g.file.size };
    }, { kind: "file", text: "The data.", name: "data.bin", size: 70000 });
    same("message seal then open: the file's bytes are the same", gotBytes && toHex(await sha256(gotBytes)), toHex(await sha256(bytes)));
    const bent = { iv: box.iv, ct: b64u(unb64u(box.ct).map((b, i) => (i === 5 ? b ^ 1 : b))) };
    await refused("message seal then open: a file box with one bit flipped", "file",
      () => openMessage({ ...post, file: bent }, bobPhoneKid, bobPhone.privateKey, bobPhone.public, bobKid, alice1, bent));
    await refused("message seal then open: the id changed outside", "id",
      () => openMessage({ ...text, id: newId() }, bobPhoneKid, bobPhone.privateKey, bobPhone.public, bobKid, alice1));
  }

  const push = await load("push.json");
  {
    const r = push.rfc8291;
    const pt = await decryptPushB64(r.body, r.ua_private, r.ua_public, r.auth_secret);
    same("push.json RFC 8291 section 5: the body opens to the plaintext", pt && b64u(pt), r.plaintext);
    const bent = unb64u(r.body).map((b, i, a) => (i === a.length - 3 ? b ^ 1 : b));
    same("push.json RFC 8291: one bit flipped does not open", await decryptPush(bent, unb64u(r.ua_private), unb64u(r.ua_public), unb64u(r.auth_secret)), null);
  }
  for (const c of push.cases) {
    const pt = await decryptPushB64(c.body, c["ua-private"], c["ua-public"], c.auth);
    same(`push.json ${c.name}: the notice opens`, pt && new TextDecoder().decode(pt), c.plaintext);
  }

  // Level 4: calls (40) and the data channel (41).
  const call = await load("call.json");
  const nameOf = {};
  for (const [name, held] of Object.entries(call.held)) nameOf[await kidOf(unb64u((await readKeySet(held)).root))] = name;
  const open4 = async (c, postName, requests = {}) => {
    const k = await xFromPrivate(hex(c["seal-private"]));
    const post = typeof postName === "string" ? call.posts[postName] : postName;
    const signerName = nameOf[call.payloads[postName]?.signer] || c.held;
    return openLevel4(post, c.kid, k.privateKey, k.public, c.root, call.held[signerName], requests);
  };
  for (const c of call.cases) {
    const name = `call.json ${c.name}`;
    let got;
    try {
      got = await open4(c, c.post);
    } catch (e) {
      record(name, false, `refused: ${e.reason || e.message}`);
      continue;
    }
    // Did this device make the offer? Its offer is among the posts it opens.
    let made = false;
    for (const other of Object.keys(call.posts)) {
      let o;
      try { o = await open4(c, other); } catch { continue; }
      if (o.kind === "signal" && o.step === "offer" && o.call === got.call) made = o.signer === c.root && o.kid === c.kid;
    }
    const signerIsOwner = got.signer === c.root;
    const does = decide({ step: got.step, signerIsOwner, madeOffer: made, urgency: call.posts[c.post].urgency,
      signed: got.signed, now: c.now, busy: !!c.busy });
    same(name, { direction: signerIsOwner ? "out" : "in", made, does },
      { direction: c.direction, made: !!c["signed-offer"], does: c.outcome });
  }
  for (const c of call.replies) {
    await accepted(`call.json ${c.name}`, () => open4(c, c.post, c.requests), c.outcome);
  }
  same("call.json glare: the lower call id wins", glareWinner(call.glare["alice-call"], call.glare["bob-call"]), call.glare.winner);
  same("call.json glare: either order", glareWinner(call.glare["bob-call"], call.glare["alice-call"]), call.glare.winner);
  {
    // What the flows lean on, worked out here rather than in spec/vectors (step 16a).
    // Glare compares ASCII: "-" (0x2D) < "0" (0x30) < "A" (0x41) < "_" (0x5F) < "a" (0x61).
    same("glare: '-' before '0'", glareWinner("0aaa", "-aaa"), "-aaa");
    same("glare: '_' before 'a'", glareWinner("aaaa", "_aaa"), "_aaa");
    same("glare: 'Z' before '_'", glareWinner("_aaa", "Zaaa"), "Zaaa");
    same("glare: a prefix wins", glareWinner("abcd", "abc"), "abc");
    // Ringing: 60 seconds of freshness either way, and 60 seconds of ring.
    same("ring: FRESH and RING_FOR are 60", [FRESH, RING_FOR], [60, 60]);
    const at = (s) => stamp(Date.parse("2026-12-01T12:00:00Z") / 1000 + s);
    const offerAt = (now, extra = {}) => decide({ step: "offer", signerIsOwner: false, madeOffer: false, urgency: "interrupt",
      signed: at(0), now: at(now), busy: false, ...extra });
    same("stale: 60 seconds old rings", offerAt(60), "ring");
    same("stale: 61 seconds old is missed", offerAt(61), "missed");
    same("stale: 60 seconds ahead rings", offerAt(-60), "ring");
    same("stale: 61 seconds ahead is missed", offerAt(-61), "missed");
    same("stale: at digest is missed", offerAt(0, { urgency: "digest" }), "missed");
    same("busy: in a call answers busy", offerAt(0, { busy: true }), "busy");
    same("busy: my own offer is ignored", offerAt(0, { signerIsOwner: true }), "ignore");
    // Glare read back from a conversation (decision 236). "A" calls "B"; "B" calls back with a lower id.
    const sig = (call, step, signer, s) => ({ call, step, signer, signed: at(s) });
    const crossed = [sig("b1", "offer", "A", 0), sig("a1", "offer", "B", 1), sig("b1", "hangup", "A", 2), sig("a1", "answer", "A", 3)];
    same("glare log: the higher id lost to the lower", lostTo("b1", crossed), "a1");
    same("glare log: the winner did not lose", lostTo("a1", crossed), null);
    same("glare log: before the loser's hangup only", lostTo("b1", [sig("b1", "offer", "A", 0), sig("b1", "hangup", "A", 30), sig("a1", "offer", "B", 31)]), null);
    same("glare log: a call back after a hangup is its own call",
      lostTo("b1", [sig("a1", "offer", "B", 0), sig("a1", "hangup", "B", 5), sig("b1", "offer", "A", 10), sig("b1", "hangup", "A", 70)]), null);
    same("glare log: an answered call did not lose", lostTo("b1", [sig("b1", "offer", "A", 0), sig("a1", "offer", "B", 1), sig("b1", "answer", "B", 2)]), null);
    same("glare log: more than 60 seconds before is not glare", lostTo("b1", [sig("a1", "offer", "B", 0), sig("b1", "offer", "A", 61)]), null);
    same("glare log: 60 seconds before is glare", lostTo("b1", [sig("a1", "offer", "B", 0), sig("b1", "offer", "A", 60)]), "a1");
    same("glare log: my own lower offer is not glare", lostTo("b1", [sig("b1", "offer", "A", 0), sig("a1", "offer", "A", 1)]), null);
    same("not taken: 422", notTaken("422"), "422 refused");
    same("not taken: timeout is 60 seconds", notTaken("timeout"), "timeout no answer in 60 seconds");
  }
  const cref = await load("call-refused.json");
  const asked = Object.fromEntries((call.payloads.request ? [[call.payloads.request.id, call.payloads.request.fields]] : []));
  for (const c of cref.client) {
    const requests = Array.isArray(c.requests) ? Object.fromEntries(c.requests.map((id) => [id, asked[id] || []])) : (c.requests || {});
    await refused(`call-refused.json client ${c.name}`, c.reason, async () => {
      const k = await xFromPrivate(hex(c["seal-private"]));
      return openLevel4(c.post, c.kid, k.privateKey, k.public, c.root, call.held[c.held], requests);
    });
  }

  const data = await load("data.json");
  same("data.json label", data.label, LABEL);
  const canon = (v) => JSON.stringify(v, (k, x) => (x && typeof x === "object" && !Array.isArray(x)
    ? Object.fromEntries(Object.keys(x).sort().map((y) => [y, x[y]])) : x));
  for (const c of data.cases) {
    const reader = new FrameReader(data.held[c.held], c.root, c.requests || {});
    const outs = [];
    let bytes = null;
    for (const f of c.frames) {
      const r = await reader.read(typeof f === "string" ? f : unb64u(f.binary));
      if (!r) continue;
      if (r.bytes) bytes = r.bytes;
      outs.push(r.show ? { show: r.show } : r.ignore ? { ignore: r.ignore } : { refuse: r.refuse });
    }
    const ok = canon(outs) === canon(c.outcome);
    record(`data.json ${c.name}`, ok, ok ? "" : `got ${canon(outs).slice(0, 200)}, want ${canon(c.outcome).slice(0, 200)}`);
    if (c.name === "file") same("data.json file: the bytes", bytes && b64u(bytes), data["file-bytes"]);
  }
  {
    // Chunking: a file of 20,000 bytes goes as 16,384 and 3,616.
    const sizes = [...chunks(new Uint8Array(20000))].map((x) => x.length);
    same("41 section 4: chunks of 16,384 bytes but the last", sizes, [16384, 3616]);
    same("41 section 4: a file of 0 bytes has no chunks", [...chunks(new Uint8Array(0))].length, 0);
    same("41 section 4: a file of 32,768 bytes has two", [...chunks(new Uint8Array(32768))].map((x) => x.length), [16384, 16384]);
  }
}

try {
  await run();
} catch (e) {
  record("the run", false, `${e.name}: ${e.message}`);
}
window.RESULTS = results;
document.title = results.every((r) => r.ok) ? "pass" : "fail";
