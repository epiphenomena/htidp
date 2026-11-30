// Messages: one row per connection with messages, newest first, with an unread mark kept here.
import { h, icon, avatar, timeEl } from "../ui.js";
import { safeUrl } from "../card.js";
import { top, displayName, isEnded } from "../parts.js";
import { isUnread } from "../messages.js";
import { keepNames } from "../push.js";

export default async function messages(ctx) {
  const list = await ctx.list("connections");
  const conns = (list.connections || []).filter((c) => c && c.id && c["last-message"]);
  conns.sort((a, b) => Date.parse(b["last-message"].at) - Date.parse(a["last-message"].at));
  keepNames(ctx, list.connections || []);
  const owner = ctx.owner;
  const requests = owner?.links?.requests
    ? h("a", { class: "btn quiet", href: "#/requests" }, icon("invites"), "Requests") : null;
  const page = h("div", null, top("Messages", { actions: requests }),
    conns.length
      ? h("ul", { class: "list panel", "data-threads": "" }, conns.map((c) => row(ctx, c)))
      : h("div", { class: "empty" }, icon("impp"), h("h2", null, "No messages"),
        h("a", { class: "btn", href: "#/" }, icon("contacts"), "Contacts")));
  page.dataset.title = "Messages";
  return page;
}

function row(ctx, c) {
  const name = displayName(c);
  const lm = c["last-message"];
  const unread = isUnread(ctx.host.acct.id, c);
  const photo = c.theirs?.photo && safeUrl(c.theirs.photo, ["https:"]);
  return h("li", null, h("a", { class: `contact-row thread${unread ? " unread" : ""}${isEnded(c) ? " is-ended" : ""}`, href: `#/m/${encodeURIComponent(c.id)}`, "data-conn": c.id },
    avatar(c.theirs?.name || name, photo || null),
    h("span", { class: "text" }, h("span", { class: "name" }, name),
      h("span", { class: "line" }, lm.direction === "out" ? "Sent " : "Received ", timeEl(lm.at))),
    unread ? h("span", { class: "dot", "aria-label": "Unread" }) : null));
}
