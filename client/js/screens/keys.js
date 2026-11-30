// Keys (20, 12 section 9): set up a root and this device, recover or add a device from the
// phrase, and the devices and host keys of the key set in force, with revoke.
import { h, icon, toast, confirmSheet, field, busy, timeEl } from "../ui.js";
import { top } from "../parts.js";
import { phraseOf, entropyOf, rootOf, newDevice, complete, wordlist } from "../keys.js";
import { randomBytes, b64u, Refused } from "../jose.js";
import { putKeys } from "../keystore.js";
import { myKeys, nextKeySet, publish, deviceName, shortKid } from "../mykeys.js";

// The phrase lives here between the steps of setting up, and nowhere else; it is dropped when
// the keys page is drawn.
let made = null;

export default async function keys(ctx, mode) {
  if (mode === "setup") return setupView(ctx);
  if (mode === "recover") return recoverView(ctx);
  made = null;
  const k = await myKeys(ctx);
  const page = h("div", null, top("Keys", { back: "#/account" }));
  page.dataset.title = "Keys";
  if (!k) {
    page.append(h("div", { class: "empty" }, icon("key"), h("h2", null, "No keys on this host")));
    return page;
  }
  const { res, set, rec, inSet, hasRoot } = k;
  if (!set) {
    page.append(h("div", { class: "empty" }, icon("key"), h("h2", null, "No keys yet"),
      h("div", { class: "row-actions", style: { justifyContent: "center" } },
        h("a", { class: "btn primary", href: "#/keys/setup" }, "Set up keys"),
        h("a", { class: "btn", href: "#/keys/recover" }, "Recover"))));
    return page;
  }

  const here = rec?.device;
  page.append(h("div", { class: "panel" },
    h("div", { class: "kv" }, h("span", { class: "k" }, "Root"), h("span", { class: "v mono", title: res["root-kid"] }, shortKid(res["root-kid"]))),
    h("div", { class: "kv" }, h("span", { class: "k" }, "Key set"), h("span", { class: "v" }, `seq ${set.seq} · `, timeEl(set.issued, "signed"))),
    h("div", { class: "kv" }, h("span", { class: "k" }, "This device"),
      h("span", { class: "v" }, inSet ? here.name : h("span", { class: "badge pending" }, here ? "Revoked" : "Not added"),
        inSet ? null : h("a", { class: "btn quiet", href: "#/keys/recover" }, "Add this device"))),
    h("div", { class: "kv" }, h("span", { class: "k" }, "Root on this device"), h("span", { class: "v" }, hasRoot ? "Yes" : "No"))));

  const revoke = async (d) => {
    if (!(await confirmSheet(`Revoke ${d.name}?`, "Revoke"))) return;
    try {
      await publish(ctx, res, await nextKeySet(res, set, rec.root, { revoke: [d.kid] }));
      toast("Revoked");
    } catch (e) { toast(e.message, "error"); }
    ctx.redraw();
  };
  const devices = set.devices.map((d) => {
    const mine = here?.kid === d.kid;
    const b = hasRoot && !mine ? h("button", { type: "button", class: "btn danger" }, "Revoke") : null;
    b?.addEventListener("click", busy(b, () => revoke(d)));
    return h("li", { class: "key-row", "data-kid": d.kid },
      icon(mine ? "check" : "key", "ico"),
      h("div", { class: "text" }, h("div", { class: "val" }, d.name, mine ? h("span", { class: "tag" }, " · This device") : null),
        h("div", { class: "lab mono" }, shortKid(d.kid), " · ", timeEl(d.added, "added"))), b);
  });
  page.append(h("section", { class: "section" },
    h("div", { class: "section-head" }, h("h3", null, "Devices"),
      hasRoot ? null : h("a", { class: "btn quiet", href: "#/keys/recover" }, "Revoke with the phrase")),
    h("div", { class: "panel" }, devices.length ? h("ul", { class: "key-rows" }, devices) : h("p", { class: "panel-pad" }, "None"))));

  page.append(h("section", { class: "section" },
    h("div", { class: "section-head" }, h("h3", null, "Host keys")),
    h("div", { class: "panel" }, h("ul", { class: "key-rows" }, set.hosts.map((x) => h("li", { class: "key-row" }, icon("connect", "ico"),
      h("div", { class: "text" }, h("div", { class: "val mono" }, shortKid(x.kid), x.kid === res["host-kid"] ? h("span", { class: "tag" }, " · This host") : null),
        h("div", { class: "lab" }, x.may.join(", "), " · ", timeEl(x.until, "until")))))))));

  if (set.revoked.length) {
    page.append(h("section", { class: "section" },
      h("div", { class: "section-head" }, h("h3", null, "Revoked")),
      h("div", { class: "panel" }, h("ul", { class: "key-rows" }, set.revoked.map((kid) => h("li", { class: "key-row" }, icon("close", "ico"),
        h("div", { class: "text" }, h("div", { class: "val mono" }, shortKid(kid)))))))));
  }
  return page;
}

// -- the words, shown

function wordGrid(phrase) {
  return h("ol", { class: "words" }, phrase.split(" ").map((w) => h("li", null, h("span", null, w))));
}

// -- set up: the words, three of them back, then publish

async function setupView(ctx) {
  const k = await myKeys(ctx);
  const page = h("div", null, top("Set up keys", { back: "#/keys" }));
  page.dataset.title = "Set up keys";
  if (!k || k.set) { ctx.go("#/keys"); return page; }
  if (!made || made.acct !== ctx.host.acct.id) {
    // Set before any await, so two draws at once share one phrase.
    made = { acct: ctx.host.acct.id, entropy: randomBytes(32), phrase: null, step: "words", ask: pickThree() };
  }
  made.phrase ??= await phraseOf(made.entropy);
  if (made.step === "words") {
    const next = h("button", { type: "button", class: "btn primary big block" }, "Next");
    next.addEventListener("click", () => { made.step = "check"; ctx.redraw(); });
    page.append(h("div", { class: "panel panel-pad" }, h("h3", { class: "words-head" }, "Write these words down"), wordGrid(made.phrase)),
      h("div", { style: { marginTop: "18px" } }, next));
    return page;
  }

  const words = made.phrase.split(" ");
  // What is typed lives in `made` too, so a redraw (a poll) does not wipe it.
  made.typed ??= {};
  const kept = (input, key) => { input.addEventListener("input", () => { made.typed[key] = input.value; }); return input; };
  const inputs = made.ask.map((i) => kept(h("input", { type: "text", name: `word-${i + 1}`, value: made.typed[i] || "",
    autocomplete: "off", autocapitalize: "off", spellcheck: "false" }), i));
  const name = kept(h("input", { type: "text", name: "device", value: made.typed.device ?? deviceName(), maxlength: 40, required: true }), "device");
  const keep = h("input", { type: "checkbox", name: "keep-root", checked: true });
  const go = h("button", { type: "submit", class: "btn primary big block" }, icon("key"), "Publish");
  const back = h("button", { type: "button", class: "btn quiet block" }, "Back");
  back.addEventListener("click", () => { made.step = "words"; ctx.redraw(); });
  const err = h("p", { class: "error-text", role: "alert", hidden: true });
  const form = h("form", null,
    h("div", { class: "panel panel-pad" },
      h("div", { class: "fields-3" }, made.ask.map((i, n) => field(`Word ${i + 1}`, inputs[n])))),
    h("section", { class: "section" }, h("div", { class: "section-head" }, h("h3", null, "This device")),
      h("div", { class: "panel panel-pad" }, field("Device name", name),
        h("label", { class: "check-row" }, h("span", { class: "check" }, keep, h("i", null, icon("check"))), "Keep the root on this device"))),
    err, h("div", { style: { marginTop: "20px", display: "grid", gap: "8px" } }, go, back));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    busy(go, async () => {
      err.hidden = true;
      const wrong = made.ask.filter((i, n) => inputs[n].value.trim().toLowerCase() !== words[i]);
      inputs.forEach((inp, n) => inp.classList.toggle("bad", wrong.includes(made.ask[n])));
      if (wrong.length) { err.textContent = `Word ${wrong.map((i) => i + 1).join(", ")}: wrong`; err.hidden = false; return; }
      try {
        const root = await rootOf(made.entropy);
        const dev = await newDevice(name.value.trim() || deviceName());
        const r = { privateKey: root.privateKey, publicB64: b64u(root.public), kid: root.kid };
        await publish(ctx, k.res, await nextKeySet(k.res, null, r, { add: dev }));
        await putKeys(ctx.host.acct.id, { device: dev, root: keep.checked ? r : null });
        made.entropy.fill(0);
        made = null;
        toast("Published");
        ctx.go("#/keys");
      } catch (x) { err.textContent = x.message; err.hidden = false; }
    })();
  });
  page.append(form);
  return page;
}

function pickThree() {
  const left = [...Array(24).keys()];
  const out = [];
  for (const r of randomBytes(3)) out.push(left.splice(r % left.length, 1)[0]);
  return out.sort((a, b) => a - b);
}

// -- recover, or add this device, from the phrase

const rec = { words: Array(24).fill(""), root: null, acct: null };

async function recoverView(ctx) {
  const k = await myKeys(ctx);
  const page = h("div", null, top(k?.set ? "Add this device" : "Recover", { back: "#/keys" }));
  page.dataset.title = "Recover";
  if (!k) { ctx.go("#/keys"); return page; }
  if (rec.acct !== ctx.host.acct.id) { rec.words.fill(""); rec.root = null; rec.acct = ctx.host.acct.id; }
  if (rec.root) page.append(await deviceStep(ctx, k));
  else page.append(await phraseStep(ctx, k));
  return page;
}

async function phraseStep(ctx, k) {
  const list = new Set(await wordlist());
  const inputs = [];
  const hint = h("div", { class: "chips word-hints", "aria-live": "polite" });
  let focused = 0;
  const showHints = async (i) => {
    const v = inputs[i].value.trim().toLowerCase();
    const m = v && !list.has(v) ? await complete(v) : [];
    hint.replaceChildren(...m.map((w) => h("button", { type: "button", class: "chip", onclick: () => take(i, w) }, w)));
  };
  const take = (i, w) => {
    inputs[i].value = w;
    rec.words[i] = w;
    inputs[i].classList.remove("bad");
    hint.replaceChildren();
    if (i < 23) inputs[i + 1].focus();
  };
  for (let i = 0; i < 24; i++) {
    const inp = h("input", { type: "text", name: `w${i + 1}`, value: rec.words[i], "aria-label": `Word ${i + 1}`,
      autocomplete: "off", autocapitalize: "off", spellcheck: "false", enterkeyhint: i < 23 ? "next" : "done" });
    inp.addEventListener("focus", () => { focused = i; showHints(i); });
    inp.addEventListener("input", async () => {
      const v = inp.value.trim().toLowerCase();
      if (/\s/.test(inp.value.trim())) {
        // A whole phrase pasted: spread it over the boxes from here.
        inp.value.trim().toLowerCase().split(/\s+/).slice(0, 24 - i).forEach((w, n) => { inputs[i + n].value = w; rec.words[i + n] = w; });
        hint.replaceChildren();
        return;
      }
      rec.words[i] = v;
      if (v.length >= 4 && !list.has(v)) {
        const m = await complete(v.slice(0, 4));
        const full = m.filter((w) => w.startsWith(v));
        if (full.length === 1 && i === focused) { take(i, full[0]); return; }
      }
      showHints(i);
    });
    inp.addEventListener("blur", () => { const v = inp.value.trim().toLowerCase(); inp.classList.toggle("bad", !!v && !list.has(v)); });
    inputs.push(inp);
  }
  const go = h("button", { type: "submit", class: "btn primary big block" }, "Next");
  const err = h("p", { class: "error-text", role: "alert", hidden: true });
  const form = h("form", { autocomplete: "off" },
    h("div", { class: "panel panel-pad" }, h("ol", { class: "words words-in" }, inputs.map((inp) => h("li", null, inp))), hint),
    err, h("div", { style: { marginTop: "20px" } }, go));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    busy(go, async () => {
      err.hidden = true;
      try {
        const entropy = await entropyOf(inputs.map((x) => x.value.trim()).join(" "));
        const root = await rootOf(entropy);
        entropy.fill(0);
        if (k.set && root.kid !== k.res["root-kid"]) throw new Error("Wrong phrase");
        rec.root = { privateKey: root.privateKey, publicB64: b64u(root.public), kid: root.kid };
        rec.words.fill("");
        ctx.redraw();
      } catch (x) {
        err.textContent = x instanceof Refused
          ? { count: "24 words", word: `Not a word: ${x.message.replace(/^word: ?/, "")}`, checksum: "Wrong phrase" }[x.reason] || x.message
          : x.message;
        err.hidden = false;
      }
    })();
  });
  return form;
}

async function deviceStep(ctx, k) {
  const { res, set, rec: mine, inSet } = k;
  const name = h("input", { type: "text", name: "device", value: deviceName(), maxlength: 40, required: true });
  const keep = h("input", { type: "checkbox", name: "keep-root", checked: true });
  const boxes = (set?.devices || []).filter((d) => !(inSet && d.kid === mine.device.kid)).map((d) => {
    const box = h("input", { type: "checkbox", name: "revoke", value: d.kid, "aria-label": `Revoke ${d.name}` });
    return [d, box];
  });
  const go = h("button", { type: "submit", class: "btn primary big block" }, icon("key"), "Publish");
  const cancel = h("button", { type: "button", class: "btn quiet block" }, "Cancel");
  cancel.addEventListener("click", () => { rec.root = null; ctx.go("#/keys"); });
  const err = h("p", { class: "error-text", role: "alert", hidden: true });
  const form = h("form", null,
    h("div", { class: "panel panel-pad" },
      inSet ? h("div", { class: "kv flat" }, h("span", { class: "k" }, "This device"), h("span", { class: "v" }, mine.device.name)) : field("Device name", name),
      h("label", { class: "check-row" }, h("span", { class: "check" }, keep, h("i", null, icon("check"))), "Keep the root on this device")),
    boxes.length ? h("section", { class: "section" }, h("div", { class: "section-head" }, h("h3", null, "Revoke")),
      h("div", { class: "panel" }, h("ul", { class: "share-rows" }, boxes.map(([d, box]) => h("li", null,
        h("div", { class: "text" }, h("div", { class: "val" }, d.name), h("div", { class: "lab mono" }, shortKid(d.kid))),
        h("label", { class: "switch" }, box, h("i"))))))) : null,
    err, h("div", { style: { marginTop: "20px", display: "grid", gap: "8px" } }, go, cancel));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    busy(go, async () => {
      err.hidden = true;
      try {
        const revoke = boxes.filter(([, b]) => b.checked).map(([d]) => d.kid);
        const dev = inSet ? mine.device : await newDevice(name.value.trim() || deviceName());
        await publish(ctx, res, await nextKeySet(res, set, rec.root, { add: inSet ? null : dev, revoke }));
        await putKeys(ctx.host.acct.id, { device: dev, root: keep.checked ? rec.root : null });
        rec.root = null;
        toast("Published");
        ctx.go("#/keys");
      } catch (x) { err.textContent = x.message; err.hidden = false; }
    })();
  });
  return form;
}
