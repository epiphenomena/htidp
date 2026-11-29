// Sign in: a host URL and a token. Accounts already kept on this device are listed to switch to.
import { accounts, signIn, useAccount, HostError } from "../api.js";
import { h, field, busy, avatar, icon } from "../ui.js";

export default async function signin(ctx) {
  const kept = accounts();
  const base = h("input", { type: "url", name: "base", required: true, autocomplete: "url", inputmode: "url",
    placeholder: "https://", spellcheck: "false", autocapitalize: "off" });
  const token = h("input", { type: "password", name: "token", required: true, autocomplete: "current-password" });
  const err = h("p", { class: "error-text", role: "alert", hidden: true });
  const button = h("button", { class: "btn primary big block", type: "submit" }, "Sign in");
  const form = h("form", { class: "panel panel-pad", novalidate: true },
    field("Host", base), field("Token", token), h("div", { style: { marginTop: "20px" } }, button), err);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    busy(button, async () => {
      err.hidden = true;
      if (!base.value.trim() || !token.value.trim()) {
        err.textContent = !base.value.trim() ? "Host is empty." : "Token is empty.";
        err.hidden = false;
        return;
      }
      try {
        ctx.signedIn(await signIn(base.value, token.value));
      } catch (x) {
        const fe = x instanceof HostError ? x.fieldErrors() : {};
        err.textContent = fe.base ? `Host: ${fe.base}` : x.status === 401 || x.status === 403 ? "Token refused." : x.message;
        err.hidden = false;
      }
    })();
  });
  const list = kept.length ? [
    h("h3", { class: "list-group-title" }, "On this device"),
    h("div", { class: "panel" }, kept.map((a) => h("button", { type: "button", class: "acct-row", onclick: () => { useAccount(a.id); ctx.switchTo(a); } },
      avatar(a.name, null, "sm"),
      h("span", { class: "text" }, h("span", null, a.name || a.owner), h("span", { class: "host" }, a.base)),
      icon("chevron", "tick")))),
  ] : null;
  const page = h("div", { class: "signin" }, h("div", { class: "box" },
    h("div", { class: "mark" }, h("img", { src: "icons/icon.svg", alt: "" }), h("h1", null, "HTIDP")),
    form, list));
  page.dataset.title = "Sign in";
  return page;
}
