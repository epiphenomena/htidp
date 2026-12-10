# /// script
# dependencies = ["httpx"]
# ///
"""Seed the dev hosts (client/dev.sh) with believable cards, views and connections.

    uv run --script client/seed.py [alice-base] [others-base]

Alice (http://127.0.0.1:8101, token a) ends up with contacts in every state: connected,
renamed, to approve, pending on their side, one-sided, and ended. At level 3 she also has a plain
conversation with Carol, two contact form notes, a push subscription and digest times. Run it
once on fresh hosts.
"""
import secrets
import sys
import time

import httpx

ALICE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8101"
OTHERS = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8102"

PEOPLE = {
    "alice": (ALICE, "a", "Alice Moreno", [
        ("org", "Riverside Bicycle Co-op", ""), ("job-title", "Head mechanic", ""),
        ("tel", "+15125550142", "mobile"), ("tel", "+15125550199", "work"),
        ("email", "alice@moreno.example", "home"), ("email", "alice@riverside.example", "work"),
        ("url", "https://moreno.example", ""),
        ("adr", {"street-address": "418 Elm Street", "locality": "Austin", "region": "TX",
                 "postal-code": "78704", "country-name": "USA"}, "home"),
        ("bday", "--04-17", ""), ("note", "Fixes bikes, bakes bread.", ""),
    ], {"Everyone": ["name", "org", "url"],
        "Friends": ["name", "tel:mobile", "email:home", "adr", "bday", "url", "note"],
        "Work": ["name", "org", "job-title", "tel:work", "email:work"]}),
    "bob": (OTHERS, "b", "Bob Okafor", [
        ("org", "Okafor & Lin Architects", ""), ("tel", "+15125550117", "mobile"),
        ("email", "bob@okafor.example", ""), ("url", "https://okafor-lin.example", ""),
        ("adr", {"locality": "Austin", "region": "TX", "country-name": "USA"}, "work"),
    ], {"Everyone": ["name", "org"], "Friends": ["name", "org", "tel", "email", "url", "adr"]}),
    "carol": (OTHERS, "c", "Carol Nguyen", [
        ("org", "Hill Country Clinic", ""), ("job-title", "Nurse practitioner", ""),
        ("tel", "+15125550163", "work"), ("email", "carol.nguyen@clinic.example", "work"),
    ], {"Everyone": ["name", "org", "job-title", "tel", "email"]}),
    "dan": (OTHERS, "d", "Dan Reyes", [
        ("tel", "+15125550188", "mobile"), ("email", "dan@reyes.example", ""),
    ], {"Everyone": ["name", "tel", "email"]}),
    "erin": (OTHERS, "e", "Erin Walsh", [
        ("org", "Walsh Coffee", ""), ("email", "erin@walshcoffee.example", ""),
        ("url", "https://walshcoffee.example", ""),
    ], {"Everyone": ["name", "org", "email", "url"]}),
    "grace": (OTHERS, "g", "Grace Lindqvist", [
        ("email", "grace@lindqvist.example", ""), ("impp", "xmpp:grace@lindqvist.example", ""),
    ], {"Everyone": ["name", "email", "impp"]}),
}


class Owner:
    def __init__(self, base, token):
        self.http = httpx.Client(headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                                 follow_redirects=True, timeout=30)
        self.owner = self.get(base + "/")

    def get(self, url):
        r = self.http.get(url)
        r.raise_for_status()
        return r.json()

    def act(self, action, body=None):
        r = self.http.post(action["href"], json=body or {})
        if r.status_code >= 400:
            raise SystemExit(f"{action['href']}: {r.status_code} {r.text}")
        return r.json() if r.content and "json" in r.headers.get("content-type", "") else None

    def list(self, name):
        return self.get(self.owner["links"][name]["href"])


def seed_person(key):
    base, token, name, entries, views = PEOPLE[key]
    o = Owner(base, token)
    o.act(o.owner["actions"]["update"], {"name": name})
    card = o.list("card")
    if len(card["entries"]) > 1:
        raise SystemExit(f"{key} already has a card; seed fresh hosts")
    for e in card["entries"]:
        if e["property"] == "name":
            o.act(e["actions"]["update"], {"value": name})
    for prop, value, label in entries:
        body = {"property": prop, "label": label}
        body.update(value if isinstance(value, dict) else {"value": value})
        o.act(card["actions"]["add-entry"], body)
    card = o.list("card")

    def pick(spec):
        prop, _, label = spec.partition(":")
        return [e["id"] for e in card["entries"] if e["property"] == prop and (not label or e["label"] == label)]

    # The views list holds summaries (12 §2): a view's actions are at its self.
    have = {v["name"]: o.get(v["links"]["self"]["href"]) for v in o.list("views")["views"]}
    vlist = o.list("views")
    for vname, specs in views.items():
        ids = [i for s in specs for i in pick(s)]
        if vname in have:
            o.act(have[vname]["actions"]["update"], {"name": vname, "entries": ids})
        else:
            o.act(vlist["actions"]["create"], {"name": vname, "entries": ids})
    return o


def view_id(o, name):
    return next(v["id"] for v in o.list("views")["views"] if v["name"] == name)


def invite(o, view, **kw):
    r = o.act(o.list("invites")["actions"]["create"], {"view": view_id(o, view), **kw})
    return r["url"]


def accept(o, url, view, note=""):
    return o.act(o.list("connections")["actions"]["accept"], {"invite": url, "view": view_id(o, view), "note": note})


def conn_with(o, name):
    """The whole connection, for its actions: the list holds summaries (12 §2)."""
    c = next(c for c in o.list("connections")["connections"] if c.get("theirs", {}).get("name") == name)
    return o.get(c["links"]["self"]["href"])


def say(o, other, text, urgency="digest"):
    """A plain message: no one has keys yet. shots.py sends the sealed ones from the browser."""
    for _ in range(30):
        conn = conn_with(o, other)
        msgs = o.get(conn["links"]["messages"]["href"])
        if "send" in msgs["actions"]:
            break
        # The peer's inbox and policy come with a fetch of their side.
        if "refresh" in conn["actions"]:
            o.act(conn["actions"]["refresh"])
        time.sleep(1)
    o.act(msgs["actions"]["send"], {"id": secrets.token_urlsafe(16), "kind": "text", "urgency": urgency, "text": text})


def level3(people):
    """Messages, policies, the contact form, a push subscription and digest times. Skipped below level 3."""
    alice, bob, carol = people["alice"], people["bob"], people["carol"]
    if "events" not in alice.owner["links"]:
        return
    # Friends may send files and interrupt, both ways; at level 4 they may call and ask for details.
    for o in (alice, bob):
        view = o.get(next(v for v in o.list("views")["views"] if v["name"] == "Friends")["links"]["self"]["href"])
        options = {x["value"] for x in view["actions"]["policy"]["fields"].get("kinds", {}).get("options", [])}
        kinds = ["text", "file"] + [k for k in ("signal", "request") if k in options]
        o.act(view["actions"]["policy"], {"may-send": True, "kinds": kinds, "urgency": "interrupt"})
    say(carol, "Alice Moreno", "Could you look at my brakes on Saturday? They squeal on hills.")
    say(alice, "Carol Nguyen", "Bring it by at ten. It is probably the pads.")
    say(carol, "Alice Moreno", "Ten works. Thank you!")
    say(carol, "Alice Moreno", "Should I bring the old pads if I still have them?")
    # The contact form, with two notes from strangers.
    form = alice.list("contact-form")
    form = alice.act(form["actions"]["update"], {"on": True}) or alice.list("contact-form")
    public = httpx.get(form["url"], headers={"Accept": "application/json"}).json()
    for body in ({"name": "Priya Shah", "email": "priya@shah.example",
                  "message": "We met at the bike swap. You said you had a spare 700c wheel."},
                 {"name": "Tom Becker", "tel": "+15125550171",
                  "message": "Do you fix cargo bikes? Mine needs a new chain and a look at the hub."}):
        httpx.post(public["actions"]["send"]["href"], headers={"Accept": "application/json"}, json=body).raise_for_status()
    # A push subscription from another device, to list (its endpoint goes nowhere), and digest times.
    pushes = alice.list("pushes")
    alice.act(pushes["actions"]["add"], {"endpoint": "http://127.0.0.1:9/push/laptop", "name": "Laptop",
                                         "p256dh": "BGLHTXNpNOgrc8R6Fjh6Rmy-Qfc4qF6qc8jJdNTNB-SzhgsjxeYfbkghAuDBTnFzu2vndm0s5kUmrwt54szuY0A",
                                         "auth": "8u8TpCRrZDsvo5ZbABVnmQ"})
    alice.act(alice.owner["actions"]["digest"], {"digest-times": ["08:00", "18:00"], "zone": "America/Chicago"})


def main():
    people = {k: seed_person(k) for k in PEOPLE}
    alice = people["alice"]
    # Connected.
    accept(people["bob"], invite(alice, "Friends", note="Bike swap"), "Friends", "From the bike swap.")
    accept(people["carol"], invite(alice, "Work"), "Everyone")
    # To approve: Alice's invite asks her to review each one.
    accept(people["dan"], invite(alice, "Everyone", review=True, note="Open day"), "Everyone", "Met at the open day.")
    # Pending on their side: Grace reviews her invites.
    accept(alice, invite(people["grace"], "Everyone", review=True), "Everyone")
    # One-sided: a visitor without a host leaves a card.
    inv = httpx.get(invite(alice, "Everyone", note="Saturday market"), headers={"Accept": "application/json"}).json()
    r = httpx.post(inv["actions"]["leave-card"]["href"], headers={"Accept": "application/json"},
                   json={"name": "Hector Ruiz", "tel": "+15125550134", "note": "The blue road bike."})
    r.raise_for_status()
    # Ended: Erin connects, then ends it; Alice's refresh finds it gone.
    accept(people["erin"], invite(alice, "Everyone"), "Everyone")
    erin_side = conn_with(people["erin"], "Alice Moreno")
    people["erin"].act(erin_side["actions"]["end"])
    alice.act(conn_with(alice, "Erin Walsh")["actions"]["refresh"])
    # A petname, and two live invites to show.
    alice.act(conn_with(alice, "Carol Nguyen")["actions"]["rename"], {"petname": "Carol (clinic)"})
    # Notes Alice kept from Bob's replies (12 §7).
    add_note = conn_with(alice, "Bob Okafor")["actions"]["add-note"]
    alice.act(add_note, {"property": "email", "value": "bob@okafor-lin.example", "label": "work",
                         "from": "Rk3vT9qLm2Wx8Zc4Np6Hd1"})
    alice.act(add_note, {"property": "adr", "street-address": "212 Congress Ave", "locality": "Austin",
                         "region": "TX", "label": "studio"})
    invite(alice, "Work", uses=25, expires=604800, note="Trade fair")
    invite(alice, "Friends", uses=1, expires=86400)
    level3(people)
    for c in alice.list("connections")["connections"]:
        theirs = c.get("theirs") or {}
        print(f"{c.get('petname') or theirs.get('name') or c['id']:<18} {c['state']:<8} theirs={theirs.get('state')} one-sided={c['one-sided']}")


if __name__ == "__main__":
    main()
