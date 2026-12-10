# Decisions

The design of level 1 was settled before this specification was written. Writing it out showed
places where a second implementer would have had to guess. Each was filled in the way the
principles point, and is recorded here: the date, what was decided, and why.

Numbers in brackets say where the rule now lives.

## 2026-11-29

### Representation (00)

1. **Choosing the form.** Only the exact media types `application/json`, `text/vcard` and
   `text/html` count in `Accept`. The highest `q` wins; a tie goes JSON, vCard, HTML; with none
   of them the answer is HTML; there is never a `406`. The form of a response does not depend on
   the `Content-Type` of the request. *Why:* browsers send `*/*` and must get a page; two hosts
   that broke ties differently would not interoperate. (00 §2)
2. **Request bodies.** Form-encoded and JSON bodies are both required, multipart is optional.
   `415` for another type, `400` for a body that cannot be read, `413` over 64 KiB, `422` with an
   `errors` list for bad fields. An action with no fields accepts any body or none. *Why:* the
   brief named the two encodings but no failure codes. (00 §5, §7)
3. **Field values in a form body.** How a boolean, an integer, a JSON value and a list (amended
   by 28) are written in `application/x-www-form-urlencoded`; an unticked checkbox is `false`;
   text is trimmed; an empty field equals an absent one when creating and clears the value when
   updating; an absent field leaves the value as it was. A name may repeat only for a `list`
   field; any other repeated field is `422`. *Why:* an HTML form cannot send `null` or leave a
   field out. (00 §5)
4. **What `max` means.** Code points for text and URLs, bytes for JSON, the largest value for an
   integer. A `list`, and a field with `options`, has no `max` (28). An unknown field type is
   treated as text. Each action has its own `href`. *Why:* `max` was listed without a unit, and
   one URL per action lets a host route without reading the body. (00 §3)
5. **Reading the HTML form.** The rules a program follows to get the same members, links and
   actions out of a page as out of the JSON: the root is the first `data-type` element; `<time
   datetime>` and `<data value>`; nested objects; lists as repeated `data-member`; scope; which
   control gives which field type, with `data-field-type="json"`; hidden inputs are not fields
   and are sent back as they are; a form may leave out fields that are not required; a page may
   carry `rel` values the JSON does not. Amended by 28: which members are integers, booleans or
   lists is read from the table in names.md, since a page cannot show it; checkboxes named in
   `_lists`, `<select>` and radio groups are fields with options, and every checkbox and radio
   has a label. *Why:* "the same information" has to be checkable, and HTML has `rel` values of
   its own (`stylesheet`, `icon`). (00 §4)
6. **`204` in JSON is `303` in HTML.** Where an action answers `204`, an HTML request gets `303`
   to a stated page. *Why:* a browser that posts a form must land somewhere. (00 §6)
7. **Errors.** Problem `type` is `about:blank`; no problem types are defined. Extension members
   `errors` and `peer-status`. An HTML error page has `data-type="problem"`. One table of status
   codes, and one order to check in: `401, 404, 410, 405, 429, 413, 415, 400, 422, 409`. *Why:*
   the status code already says what a client needs; a fixed order makes hosts answer alike when
   two things are wrong at once. (00 §7)
8. **Unknown values.** A resource with an unknown `type` is a failed fetch, or a skipped item in
   a list. An unknown `state` is treated as `pending`. A name a host invents is an `https` URL;
   in a card it starts `x-`. *Why:* must-ignore needs a rule for values as well as for names, and
   `pending` is the reading that shows nothing it should not. (00 §8)
9. **Secret URLs.** The secret is in the path; 22 base64url or 32 hex characters carry the 128
   bits; URLs under a secret URL are as secret; `X-Robots-Tag: noindex`; logs keep at most 6
   characters; a wrong secret is `404`; URLs are compared as exact strings; at most 2,048
   characters, no fragment, no user or password. *Why:* "at least 128 bits" does not say where or
   how, and comparing URLs any other way invites mismatches between hosts. (00 §10)
10. **Fetch rules in numbers.** 5 seconds to connect, 10 in all; the list of blocked address
    ranges, checked against the address actually connected to; a POST follows only `307` and
    `308`; `Accept: application/json`; no credentials sent. A photo is fetched under the same
    rules with a 1 MiB limit, and fetching it is optional. *Why:* the brief gave the rules in
    words; two hosts need the same numbers. (00 §11)
11. **Caching.** The ETag differs between forms. `max-age=3600` recommended on a side, `86400`
    the most; `private, max-age=N` in one header; an invite is `private, no-cache`. *Why:* the
    brief had `max-age` and `Cache-Control: private` in different places without saying how they
    combine. (00 §12)
12. **Times and ids.** Times are UTC, ISO 8601, whole seconds, ending in `Z`. An id is 1 to 64 of
    `A-Z a-z 0-9 _ -`. (00 §13)

### Connect (10)

13. **Invite limits and answers.** Uses 1 to 1,000; life 60 seconds to 30 days; an optional
    `expires` member; `404` for an unknown invite and `410` for a dead one, which a host may
    forget after 30 days; CORS on GET only; an invite page MUST show both `connect` and
    `leave-card`. *Why:* "single use or N uses, expiry" had no bounds. (10 §2)
14. **The card on an invite.** With review off, the invite shows the card of its view. With
    review on, it shows the name only. Reading an invite spends no use. *Why:* an invite that
    showed the card would let anyone holding it skip the review. (10 §2.3)
15. **The `vcard` link.** A separate URL that always answers `text/vcard`. The vCard never holds
    the secret URL. A pending side has no vCard. *Why:* a page with no script cannot set an
    `Accept` header, so "offers the vCard" needs a link. (11 §7)
16. **`connect` in detail.** The order of the checks; `422` for a `side` the host may not fetch;
    Alice's side shows the `peer` digest (29) from the moment it is made; Bob's host takes the peer URL
    from `Location`, or from `links.self`; Bob's host retries `connect` twice and ends its side
    if all fail; Alice's host does not fetch before it answers; a repeat with the same `side`
    returns the same side, even after the invite is spent, and ignores the other fields; `keys`
    is at most 16,384 bytes. *Why:* these are the points where the two hosts' code meets. (10 §3)
17. **The check of Bob's side.** First try within 10 seconds; at least 5 tries over at least 10
    minutes; give up, and end, after 24 hours; a `peer` digest that is not the digest of Alice's
    side URL ends the connection at once; the use is not given back; Alice's card is served meanwhile. *Why:* "fetches Bob's
    side" had no schedule and no failure rule. (10 §3, step 5)
18. **What a fetch of the other side means.** `410` is ended. `404`, `5xx`, a timeout, a body
    that is not a `connection`: failed, keep the last copy, try again from 1 minute up to 24
    hours apart. `301` and `308` update the stored peer URL once the new side's `peer` digest
    checks out. A side that turns `pending` has its card dropped. *Why:* only `410` was defined.
    (10 §5)
19. **`changed`.** The receiver fetches within 60 seconds, may fold several into one, and may
    limit to one a minute; it answers `204` or `429`. The sender does not retry. It is sent when
    the card, state, name or `peer` digest changes. *Why:* `changed` is a hint; polling is the
    safety net. (10 §5.1)
20. **`end`.** `204`. The ender tries up to 3 times in an hour and counts `204`, `410` and `404`
    as done. An ended side answers `410` on its action URLs too. *Why:* the other host may be
    down when a connection ends. (10 §6)
21. **`moved`.** `204` on success, `422` for a bad URL, `409` when the new side does not check
    out. The fetch is done before answering. A repeat with the same URL is `204`. The sender
    retries for 7 days. The old host must not answer `410` for a side that moved. The new side's
    `peer` digest may be the digest of any URL the receiver's side has had, not only the present
    one. *Why:*
    without the last rule, two people who move at the same time lock each other out. (10 §7)
22. **Which actions a side shows.** `changed` and `moved` only when there is a peer; a one-sided
    side shows only `end`. A pending side may time out after 30 days. (10 §4)
23. **`leave-card`.** `name` is always required; the `card` field replaces `tel` and `email`.
    Limits: `tel` 32, `email` 254, `card` 16,384 bytes. When the invite has review on, the
    visitor's side is `pending` like any other. Posting twice makes two connections. *Why:* see
    the note on the brief below. (10 §8)
24. **Rate limits.** Suggested numbers for `429` on invites and sides. *Why:* so that tests and
    polite clients agree on what is reasonable. (10 §9)

### Card (11)

25. **Card details.** `name` is required and falls back to the name of the side or invite. An
    `h-adr`'s `value` is its parts joined by a comma and a space. A labelled address is an
    `h-adr` inside an `h-x-labeled`. `photo` may be `{value, alt}`. `email` and `tel` are marked
    `p-`, not `u-`, so they parse to the bare address and number. Limits: 1,024 characters a
    value, 100 values, 16 KiB. `bday` may be `--MM-DD`. The vCard mapping, with `mobile` as
    `TYPE=cell` and unknown properties left out. A list of URL schemes that may become links.
    *Why:* each is a place where a microformats2 parser, or a vCard reader, does something a
    reader of the brief would not guess. (11)

### Owner interface (12)

26. **What the owner interface needed beyond the brief.**
    - `update` on the owner, to set the name. *Why:* something has to.
    - `name` on invite `create`; `expires` as whole seconds from now. *Why:* an invite has a
      `name`, and a form field cannot easily hold a time.
    - Address parts as flat fields. *Why:* a plain HTML form can send them.
    - Lists and items have types of their own (`owner-views`, `owner-view`, and so on), and
      every list links back to `owner`. *Why:* every resource has a `type`.
    - `theirs.note`. *Why:* the note sent with `connect` had nowhere to be shown.
    - `state: "ended"` and `remove` on a connection. *Why:* an owner should see that someone
      ended a connection, not find it gone.
    - Links `side` and `peer` on the owner's connection (only the owner sees the peer URL; see
      29); the `was` list; the optional `forward` action. *Why:* a move needs them; see the note
      on the brief below.
    - `export` is a POST that answers with a download; `import` answers `409` unless the owner
      is empty; ended connections and invites are not exported. *Why:* merging two address books
      is a different and harder job.
    - `accept` and `refresh` answer `502` with `peer-status` when the other host fails.
    - Lists are not paged. Removing a view in use is `409`. A new entry is in no view. A removed
      entry leaves every view. Cookie sessions check `Origin`.
    (12)

### This specification

27. **File names.** A request schema is `<type>_<action>.json`. An example is checked against
    the schema whose name is the example's name up to the first dot. `links` and `actions` have
    schemas and examples of their own. An HTML example has a JSON twin and must agree with it.
    So does a `.vcf` example (30). (README)

### Step 1b: lists, the peer digest, owner pages

The brief is `bearings/steps/01b-spec-patch.md`.

28. **Lists are clicked, not typed.** A new field type `list` and a field member `options`, an
    array of `{value, label}`. A `list` has options and is shown as checkboxes; a `text` field
    with options is a `<select>` or radios. A hidden `_lists` input names each list field in a
    form, so a host can tell "none ticked" from "left out". Values outside the options are `422`.
    A list is never required and has no `max`; a field with options has no `max`. The form shows
    the current value, the member of the same name on the resource, ticked or selected. Entry
    labels are built one way (`tel (mobile): +15555550100`) so two hosts show the same page.
    Used for `entries` of a view, `also` and `except` of `share`, and every `view` field: `share`,
    invite `create` and `accept`. The `json` type stays for `keys`, `card`, `data` and `extra`.
    *Why:* in a page with no script the owner had to type a JSON list of ids. Amends 3, 4 and 5.
    (00 §3, §4, §5; 12 §2; names.md)
29. **A side shows a digest of the peer URL, not the URL.** The side's `peer` member is `sha256:`
    and the unpadded base64url SHA-256 of the exact peer URL string, in UTF-8. The `peer` link is
    gone from sides; a side MUST NOT show the peer URL in any form. Every check that compared
    `links.peer` with a URL now compares the digest with the digest of that URL. The owner's own
    connection still shows both URLs. The digest has no salt; a 128-bit secret cannot be guessed
    from it. *Why:* one leaked side URL gave away the other side's URL too, so one leak exposed
    both people. Now the holder of a leaked side can read that card and end or move that side,
    and no more. Amends 16, 17, 18, 19, 21 and 26. (10 §1, §3, §4.2, §5, §7, §8, §9; 12 §7, §8)
30. **Owner pages and vCard examples are checked.** HTML twins for `owner-card`, `owner-view` and
    `owner-connection`; vCard twins for `connection.active` and `connection.labelled`. The
    checker reads nested resources, objects, lists, options, `_lists` and `<select>`, checks that
    the current value is ticked, and reads a vCard strictly: line ends, 75-byte folding,
    unfolding and unescaping, then compares it with the mapping of 11 §7. The `.vcf` files in
    the repository end lines in LF; the checker accepts LF or CRLF in a file but not both, and a
    host still sends CRLF. *Why:* the HTML of the owner interface was the part least checked,
    and the vCard had no example. (README; check.py)

### 2026-11-29 Step 2: what the first host found

The brief is `bearings/steps/02-python-host.md`. Building `hosts/python` turned up these gaps.

31. **The vCard URL of a side that is not active.** 11 §7 said a `pending` side has no vCard form
    and no `vcard` link, but not what the URL answers if a host has one. It answers `404` while
    the side is `pending` and `410` once the side has ended. *Why:* the link is gone, but a URL
    that was shown once may still be asked for; it should not hand out a card the side does not
    show. (11 §7)
32. **What a failed `accept` leaves.** 12 said "nothing is left behind" on `502`, and 10 §3 said
    Bob's side answers `410`. The two now say the same: no connection is listed, and the side made
    for the attempt answers `410` for good. *Why:* a `connect` can land at the inviter after the
    invited host has given up; the `410` is what ends it there at the check. (12 §7)
33. **A forwarded connection.** 12 §8 said what the old side URL answers after `forward`, but not
    what the owner's connection becomes. It keeps its `state` and links, shows only `rename` and
    `remove` (the rest are `409`), is not exported again, and stops fetching the peer. `remove`
    ends the forwarding, and the old URL then answers `404`, not `410`. *Why:* a forwarded
    connection lives on at the new host; `410` from the old one would tell a late peer it ended.
    (12 §7, §8)
34. **`import` and live invites.** `import` replaces the views, and an owner with no entries and
    no connections may still have invites, which name views. The host revokes them first.
    *Why:* an invite whose view no longer exists cannot be accepted honestly. (12 §8)
35. **A bad card from a peer.** 10 §5 said what a fetch that fails looks like, but not a side that
    passes every check and carries a card that breaks 11 §1. The card is not stored, the rest of
    the side is, and the fetch does not fail; a `state` the host does not know is stored as
    `pending`. *Why:* failing the fetch would, during the check of step 5, end a connection over
    one bad value; keeping the bad card would put it in front of the owner. (10 §5)
36. **A refused cookie POST.** 12 §1 said a cookie-signed POST from another origin is refused,
    without the status. It is `401`, as if not signed in. *Why:* every host answers it the same
    way, and the suite can test it. (12 §1)
37. **The proof-of-concept sign-in page.** 12 §1 said the hosts here start an HTML session on "a
    sign-in page that takes the same token", but not where the page is or what the field is
    called. Without a session an owner page answers `401` with the page (or `303` to it); its POST
    form has a field named `token`. *Why:* the conformance suite signs in as a browser would, and
    must find the form on any of the three hosts. (12 §1)
38. **A refused address in `accept`.** 12 §7 gave `422` for an invite URL the host may not fetch
    and `502` for one it could not fetch, which left an address literal such as
    `https://127.0.0.1/` between the two. It is `422`: the host knows without a lookup. A name
    that resolves to a refused address is found only on connecting, and is `502`. *Why:* the
    cause is in the URL the owner typed, and two hosts should answer it alike. (12 §7)

### 2026-11-29 Step 4b: lists carry summaries

The brief is `bearings/steps/04b-list-summaries.md`. Step 4 found that every item of the
connections list carried the whole connection, `share` included, with one option per card
entry in each of `also` and `except`. The list grew as connections times entries: at 200
connections and 100 entries the Python host served 2,546,790 bytes of JSON and 4,594,285 of
HTML.

39. **Some lists hold summaries.** A summary is what a list screen needs and a `self` link to the
    full item, which carries the actions and their options. *Why:* an action belongs where it
    can be used (00 §9), and a list row is not that place; a list should grow with its length
    and nothing else. (00 §3; 12 §2)
40. **A summary has a type of its own.** It is the item's `type` with `-summary` added, and its
    `actions` is `{}`. *Why:* a nested item needs a `data-type` for its `self` link to belong to
    it rather than to the list (00 §4, rules 2 and 8). Keeping the item's own type would break
    "a GET of its `self` gives the same object", and a reader could not tell a cut-down item from
    a whole one. A type that is not known is skipped (00 §8), which is the right thing for a
    reader that expects whole items. (00 §3; 12 §2; names.md)
41. **Which lists.** The connections list and the views list hold summaries: the `share` action
    of a connection and the `update` action of a view each carry one option per entry. The card's
    entries and the invites are held whole: an entry's `update` has fixed fields, and an invite's
    `revoke` has none, so neither grows with anything but the item. A view summary is the view
    less its actions: `id`, `name`, `entries`. The lists' own actions (`accept`, `create`) keep
    their options; there is one of each per list. (12 §2, §5, §7)
42. **What a connection summary carries.** `id`, `state`, `one-sided`, `petname`, and `theirs`
    with `name`, `state`, `fetched`, `summary` and `photo`. Two of these depart from the brief
    (below, "Where the brief was changed", 7 and 8): `photo` and `fetched` sit inside `theirs`
    with `summary`, where `fetched` already was, so that a summary is a subset of the item at
    the same paths and one client function reads both. And the summary also keeps the links
    `side` and `peer` and the list `was`, which the brief did not list. *Why:* the move (12 §8, steps 3 and 4) and any client
    that finds a connection by its side would otherwise GET every item; these are a few URLs
    each, bounded per item. Left out: `name`, `view`, `also`, `except`, `created` and
    `theirs.card`. (`theirs.note` was left out too, until 45.) (12 §7)
43. **The `summary` line is the host's.** At most 120 code points, made from their card; when the
    card gives nothing the host MAY use `theirs.note`. The Python host takes the first two of
    organisation, phone, email, web site and address town, joined by ` · `, with a North
    American phone number grouped as `+1 512-555-0117` and a web site without `https://`.
    *Why:* that is the line the client drew before, so the contacts list looks the same; a
    client shows the line as it is, so hosts may differ. (12 §7)
44. **No paging at level 1.** *Why:* with summaries a list grows with its length alone. At 200
    connections and 100 entries the Python host now serves 74,532 bytes of JSON (about 370 a
    connection) and 153,537 of HTML, a thirtieth of before, so even a large address book is a few
    hundred KB. Paging can be
    added later as a `next` link on the list, by must-ignore (00 §8): a reader that does not
    know the link reads the list as before and breaks on nothing. It sees only the first page,
    so a host would page only a list too long to serve whole. (12 §2)
45. **The summary keeps `theirs.note`.** At most 240 characters an item. *Why:* people search
    their contacts for where they met ("bike swap"), and a list of summaries without the note
    could not find it without a GET for every contact. (12 §7)
46. **A connection's display name is the same rule in list and item:** the petname, else
    `theirs.name`, else the name on their card. This is a client rule, not a protocol one; the
    host does not rewrite `theirs.name`, which keeps meaning the name their side gives. *Why:*
    the list holds no card, so a rule that preferred the card's name showed one name in the
    list and another on the contact screen. (client/js/parts.js)

### 2026-11-29 Step 5: what the second host found

The brief is `bearings/steps/05-workers-host.md`. Building `hosts/ts` from the spec alone turned
up these gaps.

47. **Another account's owner URLs.** 12 §2 said an unknown item answers `404`, but not what a
    signed-in owner gets at another account's URL. It is `404`, and one account's URLs are never
    another's, the card's included. *Why:* the first draft of this host served every account's
    card at `/me/card`, so a URL copied from one account showed another's data; the suite's
    `test_other_account_gets_404` caught it. (12 §2)
48. **A peer's name over 80 characters.** 10 §5 said what a bad card or an unknown state does to
    a fetch, but not a `name` past the limit. It is cut to its first 80 characters; a missing one
    keeps the name held. The fetch does not fail. *Why:* as with the card (35), failing the fetch
    during the check would end a connection over one long value. (10 §5)
49. **A connection ended by the check posts no `end`.** 10 §3 step 5 ends the connection on a
    different digest or after 24 hours, and 10 §6 has the owner's end post `end`, which left the
    check's ending open. It posts nothing. *Why:* the side it would post to was never shown to be
    the other end; posting there is the very request a liar's `connect` wants made. (10 §3)
50. **A cookie POST with no `Origin`.** 12 §1 refuses a POST whose `Origin` names another origin.
    One with none is not refused for that alone. *Why:* some older browsers and privacy tools
    drop the header on same-site forms; the cookie is `SameSite=Lax`, which a cross-site POST
    does not carry, so the missing header opens nothing. (12 §1)
51. **The owner's first name.** 12 §3 said a host sets `name` when the owner is set up, not to
    what. The hosts here start it from the account's name in `HTIDP_ACCOUNTS`: the Python host
    capitalises it (`zed` gives `Zed`), the Workers host keeps it as given, and a client does not
    rely on either. *Why:* the name must be 1 to 80 characters from the start, and the account
    name is the one the host has. (12 §3)
52. **Rule 2 on a platform that resolves out of sight.** 00 §11 rule 2 checks the address the
    connection is made to. A Worker's `fetch` never shows it. Such a host refuses loopback names
    and address literals in the refused ranges, runs only where the platform does not reach those
    ranges, and says so in its README. *Why:* the alternative is a rule one of the three hosts
    cannot keep; this keeps its intent and states the gap. (00 §11; hosts/ts/README.md)
53. **`localhost` in `accept` is `422`.** Decision 38 gives `502` for a name found to resolve to a
    refused address. `localhost` and names under `.localhost` are loopback by definition (RFC
    6761), so outside development they are refused without a lookup and answer `422`, as a
    literal does. *Why:* 38's own reason: the cause is in the URL the owner typed. (12 §7)

### 2026-11-29 Step 6: what the third host found

The brief is `bearings/steps/06-go-host.md`. Building `hosts/go` from the spec alone turned up
these gaps. Each is a clarification. One, 58, settles a case where the other two hosts were seen
to differ, and so changes what one of them does.

54. **`errors` on an HTML problem page.** 00 §7 named the page's members as `status`, `title`
    and `detail`, and said `errors` SHOULD be on "the object", which read as the JSON one. The
    first draft of this host printed the errors as a plain list, and the suite's
    `test_422_with_errors` failed its HTML run. `errors` and `peer-status` are members of the
    page too, by 00 §4. *Why:* 00 §4 makes the page and the JSON one resource; a member found in
    one and not the other breaks that. (00 §7)
55. **The first check may wait.** 10 §3 step 5 asks for the first try within 10 seconds. A try
    made the instant Alice's host answers can only find no peer, since Bob's host has not yet
    read the answer. A host MAY wait a second or two; this one waits 2 s. *Why:* the first try
    otherwise costs a request and finds nothing. The suite's HTML run also reads a new side
    twice in a row and expects the same answer both times; a check that ends a liar's connection
    between those reads failed `test_check_finds_410` and `test_check_finds_other_digest` for this
    host. (10 §3)
56. **A side action that is not shown answers `404`.** 10 §4 lists when a side shows `changed`
    and `moved`, but not what a POST gets where one is not shown, as on a one-sided side. It is
    `404`: the side offers no such URL (00 §9). 12's rule of `409` for an action not shown is for
    the owner interface, where the action's URL is known to the owner. *Why:* both other hosts
    answer `404` there when probed through their `run` scripts, and a `409` would tell a guesser
    that the URL exists. (10 §4)
57. **The order of `import`'s checks.** 12 §8 gave `409` for an owner who is not empty and `422`
    for a bad dump, but not which comes first. A missing or oversized `data` is `422`, then the
    `409`, then the dump is read. *Why:* 00 §7's order puts `422` before `409` for the fields;
    reading a 4 MiB dump for an owner who may not import at all is wasted work, and both other
    hosts were seen to answer `409` to a bad dump from an owner who is not empty, and `422` to
    a body with no `data`. (12 §8)
58. **An empty string for a `json` field.** 00 §5 rule 3 says a `json` field in a JSON body is
    the value itself, and rule 8 says an empty string is no value, but only for fields that are
    not required. So `{"data": ""}` to `import` was either a missing field (`422`) or a value
    that is not a dump. Probed through their `run` scripts, the Python host answered `422` and
    the Workers host `409`, at an owner who is not empty. A blank string for a `json` field now
    counts as left out, in either body. *Why:* no `json` field here takes a string, and a form
    that sends `data=` already means "missing"; the two bodies should not answer differently
    (00 §4). The Workers host must change to answer `422` there. (00 §5)

### 2026-11-29 Step 7a: keys

The brief is `bearings/steps/07a-spec-keys.md`. Its eleven decided items are 59 to 69. What the
brief left open is 70 on, each settled from 00 and the plan without stopping to ask. Nothing
here changes what a level 1 host or peer does (20 §13).

59. **Primitives.** Ed25519 signs, X25519 seals (part two), SHA-256 hashes; HPKE for part two is
    DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, AES-128-GCM. Everything signed is a JWS in compact
    form with `alg: EdDSA`, or an HTTP message signed by RFC 9421, and is checked as the bytes
    sent. *Why:* all four runtimes have these (WebCrypto has no ChaCha20), and no canonical JSON
    means no two readers can disagree on what was signed. (20 §3)
60. **One root key per person,** across every connection. *Why:* "I am who I was" needs one
    identity. The cost, stated in 20 §1 and §14: contacts who compare notes can link the
    connections. Per-connection roots can come later as their own capability. (20 §1)
61. **The recovery phrase is the root.** 24 BIP39 English words, 256 bits and BIP39's 8-bit
    checksum; no PBKDF2 and no passphrase; the seed is HKDF-SHA256 of the entropy with salt
    `htidp root key` and info `ed25519`; PKCS #8 is the fixed prefix and the seed. The word list
    is vendored with its SHA-256 (`2f5eed53...b24dbda`, checked against the list itself). *Why:*
    one thing to write down, readable aloud, with a checksum that catches a slip; PKCS #8 is the
    only way WebCrypto takes the seed as a key that cannot be read back. (20 §4)
62. **Devices make their own keys** and keep them; keys never live on the host. *Why:* a host
    that held them could act as the owner. (20 §5)
63. **The key set** is one JWS signed by the root, with `type`, `root`, `seq`, `issued`,
    `devices`, `hosts`, `revoked`. Keys are raw bytes in base64url; a kid is `sha256:` and the
    base64url SHA-256 of the raw key, as the peer digest is. A peer holds the highest `seq` per
    connection. *Why:* the host can serve a key set but not forge one, and a replay of an old one
    is caught from the second fetch on. (20 §7, §8)
64. **Host keys sign between hosts.** Each account has an Ed25519 host key, listed by the root
    under `hosts` with `may` and `until`. The host signs requests to peers by RFC 9421 and signs
    its side and `keys` responses. Once both sides are keyed, a side refuses unsigned `changed`,
    `end` and `moved` with `401` (72 drops `forward`). *Why:* those requests run with nobody
    there to sign, and this closes the hole where a leaked side URL can end or move a
    connection, with no owner key on the host. (20 §6, §9)
65. **The handshake** carries the key set as a JSON string in the reserved `keys` field of
    `connect`. A JWS is at most 16,382 bytes, since the field is 16,384 and the string adds two
    quotation marks. At full length and the caps, 26 to 47 devices fit (20 §7.4); the cap is 16.
    *Why:* level 1 reserved the field for this and a level 1 host ignores it. (20 §8.2)
66. **Verifying a contact,** in person by `#k=<root kid>` in the invite's fragment, or by a
    safety number: SHA-256 of the two raw roots sorted and joined, modulo 10^60, as 12 groups
    of 5 digits. *Why:* the key set proves continuity, and only the two people can say whose
    root it is. Sorting makes both see one number. (20 §10)
67. **Recovery and revocation.** The phrase makes the root again on a new device; the client
    publishes a key set with a higher `seq`, the new device added and the lost one revoked;
    contacts see continuity hold. A new root is a new identity. (20 §11)
68. **Owner interface.** An `owner-keys` resource with the key set and this account's host key,
    and `publish`; each connection gains `theirs.keys` and `verified`, set by `verify`. (12 §7,
    §9)
69. **Two limits in the text.** Level 2 proves that keys continue (and, in part two, that a
    domain vouches), not who someone is in law. A web client is no defence against the host
    that serves its script; it SHOULD be served from another origin than the host that stores
    sealed content. *Why:* people will assume more than this proves unless they are told. (20 §1)
70. **The `#k=` fragment lives only in the QR code drawn face to face.** `owner-invite.url` never
    holds it. Bob's client keeps the kid and strips the fragment before it posts `accept`; a
    level 2 host strips one too. *Why:* 00 §10 gives a URL here no fragment, so a level 1 host
    answers `422` to one; keeping it out of every stored URL keeps that to the one case in 20
    §13. (20 §10.1)
71. **The inviter's key set reaches the accepter by the side's `keys` link.** The `201` of
    `connect` holds Alice's side; when Alice has published, it shows `keys`, and Bob's host
    fetches it. *Why:* `connect` has no answer body of its own to carry a JWS, and the side
    already is the answer. See "Where the brief was changed", 9. (20 §8.2)
72. **`forward` is not refused with `401`.** It is an owner action behind sign-in, not a
    request between hosts. See "Where the brief was changed", 10. (20 §9.3)
73. **An unknown `keyid` causes one fetch of `keys` a minute,** per connection, before a refusal.
    For `moved` the key set is the one at the new side's `keys`, and it must come out `accept` or
    `same`. A `401` to `moved` is repeated for 7 days with the other answers 10 §7 repeats.
    *Why:* a host key may have been rotated since the last fetch, and a move changes the host
    key by definition. The minute keeps a stranger from making a host fetch on every request.
    (20 §9.2, §9.3)
74. **No downgrade.** A host never drops a peer key set it holds. A peer that stops serving
    `keys` changes nothing. *Why:* else a thief with a side URL and a host that withheld `keys`
    would be back to level 1 rules. (20 §8.3)
75. **When `401` is given, and where it sits.** Only when the side's owner has published and
    the side's host holds the peer's key set for this connection. The order on `changed`, `end`
    and `moved` is `404`, `410`, `405`, `429`, `413`, `401`, `415`, `400`, `422`, `409`; `401`
    comes after `413` because the body must be read to check its digest. The `401` carries
    `WWW-Authenticate: Signature` and SHOULD carry `Accept-Signature`. *Why:* a side keyed on one
    end only must keep working with a level 1 peer. (20 §9.3; 00 §7)
76. **The keys check in `connect`.** After the `410` for a dead invite and before the other
    `422` checks: a `keys` string that fails 20 §7.3 is `422` on `keys`; then a request not
    signed by a host key that key set lists with `peer-requests` is `401`. A `keys` that is not a
    string is ignored, as at level 1. *Why:* a dead invite should say so whatever is sent; the
    signature can only be checked against the key set in the same body. (20 §8.2; 10 §3)
77. **Every request to a peer is signed, GETs too, but GETs are not refused.** *Why:* after a
    move a host goes unsigned until the owner publishes a key set listing the new host key (20
    §12). (A rotation does not, since the old key signs until then; 20 §6.) Refusing GETs
    would cut off card reads in those gaps, and the brief limits `401` to the requests that change
    state. Signing GETs now lets a later level refuse unsigned ones. This leaves a
    leaked side URL able to read the card (Known to be thin). (20 §9.1, §9.3)
78. **Signed responses are not checked against the clock.** *Why:* the reader chose the URL and
    reads it over TLS; only the key and the bytes matter, and a clock window would fail a
    cached `200`. (20 §9.4)
79. **The peer `keys` resource sits under the side's secret,** with the side's headers, and the
    side's `ETag` changes whenever the owner publishes. *Why:* a public key set would link every
    connection to one root for anyone; the `ETag` lets a peer learn of a new key set with the
    fetch it already makes. (20 §8.1)
80. **The JWS header is exactly `{"alg":"EdDSA","kid":"<root kid>"}`.** A reader refuses a header
    with `crit` or another `alg`. *Why:* one fixed header leaves nothing to negotiate. (20 §7.2)
81. **The reader's order and reason names:** `too-long`, `form` (which takes duplicate member
    names), `header`, `payload`, `kid`, `signature`, `keys`. The caps are 16 devices, 4 host keys,
    32 revoked, device names of 1 to 40 code points, `may` of 1 to 8 values, and `seq` from 1 to
    2^53 − 1. *Why:* named reasons make the vectors exact; duplicates are refused because JSON
    readers differ on which one they keep; 2^53 − 1 is the largest integer JavaScript holds
    exactly. (20 §7.3)
82. **Only the key set with the highest `seq` counts.** A key not listed there counts for
    nothing; `revoked` is for people to read. *Why:* one rule, and dropping a key is enough to
    end it. (20 §7.1)
83. **The outcomes of holding a key set:** `accept`, `same`, `conflict`, `lower`, `new-root`. A
    conflict is kept as `theirs.keys.conflict` and an offered new root as `theirs.keys.offered`;
    the held set stays in force for both. *Why:* both mean the owner must decide, and neither
    may happen by itself. (20 §8.3; 12 §7)
84. **`owner-keys` and `publish`.** `publish` takes `jws` and `new-root`; the host refuses with
    `422` a key set that fails 7.3, a new root without `new-root`, a `seq` that does not grow,
    or one that does not list this host's key with `peer-requests`. On success it posts
    `changed` to every peer. A host rotates its key by showing the new one and signing with the
    old until a key set lists the new. *Why:* a host must never be left serving a key set that
    disowns its own key. (12 §9; 20 §6)
85. **`verify` names the root it is about,** in `root-kid`. A `root-kid` that is the offered
    one adopts the offered key set. *Why:* a new key set can arrive while the owner reads the
    page; naming the root stops a tick from vouching for a key the owner never saw. (12 §7)
86. **The host shows `safety-number`; a client SHOULD compute it.** *Why:* a client with no
    script still needs it, but the host is the party the comparison guards against. (20 §10.2)
87. **Export and import carry keys.** The dump holds the owner's key set and each connection's
    `theirs.keys` and `verified`. Import checks each key set but not that the owner's lists the
    new host's key; a key set already published at the new host stays when it has the dump's
    root and a higher `seq`. *Why:* the owner can only sign for the new host key after reading
    it there, so the order of publish and import must not matter. (12 §8; 20 §12)
88. **Reading a phrase.** Lowercase, split on white space, and a reader MAY take a word by its
    first 4 letters. *Why:* BIP39 words are unique in 4 letters, and people write phrases by
    hand. (20 §4)
89. **Device keys are only listed in part one.** *Why:* part two (7b) defines what they sign
    and seal; listing them now means a key set made today serves then. (20 §5)
90. **`root-kid` and `host-kid`.** The owner and connection members are named so, not `root`.
    *Why:* `root` in the payload is the key, not its kid. (12 §7, §9)
91. **A writer SHOULD NOT write `\u` escapes** in a payload. *Why:* at the caps, escaped
    four-byte names grow from 4 bytes a character to 12 and the key set no longer fits. (20 §7.2,
    §7.4)
92. **A stolen root's only remedy is a new root.** *Why:* the root signs every key set; nothing
    above it can disown it. (20 §11)

### 2026-11-29 Step 7b: vouching, signing, sealing

Decided before writing (the brief, `bearings/steps/07b-spec-vouch-sign-seal.md`):

93. **An organisation is an identity like a person, anchored to a domain.** Its root and key set
    are served at `https://<domain>/.well-known/htidp-org`, a static file; no host is needed.
    What a vouch proves is that whoever controls that domain vouches for a key, said in those
    words. *Why:* a domain is the one name for a company that people already check, and a
    static file is something any company can put up. Saying "controls the domain" and nothing
    more keeps a client from claiming legal identity. (21 §1, §3)
94. **A vouch is a JWS signed by the organisation's root or by a root vouched for with
    `may-vouch`; a chain is at most 3 links; the verifier checks every link, every `until`,
    the revoked list and that the last subject is the connection's root.** *Why:* a company
    delegates to offices and team leads, but a long chain is hard to read and to revoke; 3
    covers organisation, office, lead. Checking the subject against the connection's root is
    what stops a vouch for Bob being shown by someone else. (21 §4)
95. **Vouches are shown per view at a side's `vouches` link; the host checks shape only; the
    client checks the chain against the domain before it shows "acme.example vouches: Support,
    until 2027-03-01".** *Why:* a representative shows the employer to customers, not to
    friends. The host is not trusted to say what the domain says, so the client fetches the
    domain itself. (21 §5; 12 §10)
96. **A signed document is a device-key JWS over the document's hash, sent as a bundle with
    the signer's key set and vouches; a bundled key set alone proves only "this root".**
    *Why:* the hash lets any file be signed without changing it; the bundle lets a reader
    check it offline. A key set in the bundle could be anyone's, so only a root the reader
    already holds gives the signer a name. (22 §4, §7)
97. **A statement is the same JWS with `text` and no document.** *Why:* the authorised message
    of level 3 needs nothing a document does not have, less the hash. (22 §5)
98. **Sealing is HPKE base mode, X25519, HKDF-SHA256, AES-128-GCM, `info` `htidp sealed`, one
    content key wrapped per recipient device and per sender device, sign then seal, with the
    head as AES-GCM associated data. The signature is not deniable, and the spec says so.**
    *Why:* all of it runs on WebCrypto; one content key keeps the content once however many
    devices; the sender's own devices must read what was sent; signing inside tells the
    recipient who sealed it, and the cost of that is evidence the recipient can show. (23)
99. **HPKE vectors are "open this"; signature vectors are exact.** *Why:* WebCrypto and most
    libraries cannot be told the ephemeral key. `check.py` has its own HPKE from primitives,
    checked against RFC 9180 A.1, so the two readings are independent. (23 §8)

Decided while writing:

100. **The organisation file is `{type, domain, keys, revoked}`, and `revoked` is not signed.**
     *Why:* the file is trusted because the domain serves it over HTTPS; signing `revoked` with
     the root would add nothing a holder of the domain could not do, and would put the root on
     a web server every time a vouch is revoked. Every fault in the file is reason `org`. (21
     §3.2)
101. **The org file is fetched with no redirects, no credentials, at most 64 KiB, and cached at
     most an hour; it is served with CORS `*`.** *Why:* a redirect could hand the file to
     another domain; a web client must be able to read it; an hour bounds how long a revoked
     vouch keeps showing. (21 §3.2)
102. **Each vouch carries `subject-key`, the subject's root public key.** *Why:* the next link is
     signed by the subject, and without its key the reader would have to fetch the subject's key
     set from somewhere. Its kid must be `subject` (reason `kid`). (21 §4.1)
103. **`until` is at most 366 days after `issued`; clocks get 300 seconds; one reason, `time`,
     covers not yet good and run out.** *Why:* 366 so that "a year from today" is always
     allowed, leap years included; 300 seconds as for signed requests (20 §9.2); both faults
     mean "not now", and the reader's answer is the same. The brief said "one year". (21 §4.1,
     §4.3)
104. **A vouch is at most 2,048 bytes.** *Why:* one with every member at its cap is 1,449 bytes,
     so the cap only binds on padding; a chain of 3 then fits a `json` field, at 6,154 bytes as
     JSON. (21 §4.2)
105. **What is shown is the organisation, the last link's role and the earliest `until`.**
     *Why:* the role is what the subject does; the chain counts only while every link does.
     (21 §4.3)
106. **The peer `vouches` resource is one flat list of JWSs, split into chains where a link's
     subject is the side owner's root.** *Why:* no grouping and no ids a peer must understand;
     a level 1 reader never fetches it. (21 §5.1)
107. **At most 8 vouches; shown per view only, not by a connection's `also` and `except`.**
     *Why:* 8 is far more than a representative holds and keeps the list at 24 links; per-view
     alone keeps one rule for the owner to reason about. (12 §10)
108. **The owner's `add` checks steps 1 to 7 of the chain and the last subject, and need not
     fetch the domain; `409` without a key set or with 8 held.** *Why:* the host checks shape,
     as the brief said, and a domain that is down should not stop the owner adding a vouch. (12
     §10)
109. **A removed view is taken out of every vouch's `views`.** *Why:* a vouch cannot point at
     a view that is gone, and unlike a connection a vouch can do without one. (12 §5)
110. **A signed payload names its `signer`, the root.** *Why:* the signed bytes then say whose
     they are, so a device two roots listed could not sign for one and be read as the other.
     (22 §3)
111. **`to` names the roots a payload is meant for; it is required inside a sealed payload, and
     the signer is always allowed.** *Why:* it stops a recipient from sealing a statement again
     to a third person as if it had been meant for them; the signer's own devices read what they
     sent. (22 §3; 23 §6)
112. **A device counts only while the highest-`seq` key set lists it, so a later-revoked device
     fails old signatures too.** *Why:* a key set lists devices now and says nothing of when a
     device stopped being trusted; refusing is the safe reading. (22 §6, §9)
113. **A bundle whose key set has another root than the one held is refused, `root`; one read
     with no key set held is `root-only`.** *Why:* the first is someone else's bundle; the second
     proves only "this root", and the client must show the root or a safety number, not a name.
     (22 §7.2)
114. **A bundle may carry a key set newer than the one held; the higher `seq` is used.** *Why:*
     a device added since the reader last fetched still checks. (22 §7.2)
115. **The wrap's HPKE `aad` is empty; the head is the associated data of the content.** *Why:*
     the content is under its own key, so binding the head there covers it once; the wrap only
     carries a key. (23 §3)
116. **A wrap's `kid` is the device's signing kid.** *Why:* every reader of the key set knows
     it; a kid of the seal key would be a second name for the same device. (23 §4)
117. **A sealed payload has no cap at level 2.** *Why:* level 2 carries none anywhere; level 3
     sets the cap for messages. (23 §7)
118. **Only a statement is sealed.** *Why:* one inner kind, with `to` required, keeps opening to
     one path. How files travel sealed is for levels 3 and 4. (23 §5)
119. **A signed document or statement is at most 16,382 bytes, the size of a key set.** *Why:*
     either then fits a `json` field as a string; at the caps a document is 8,671 bytes and a
     statement 14,905. (22 §4.4)
120. **An organisation's key set may list devices, and they may sign.** *Why:* a front desk
     signing a receipt is an organisation signing; nothing about it differs from a person.
     (21 §3.3)
121. **Vouch ids are random, from at least 16 bytes.** *Why:* `revoked` names them, and a guessable
     id would let anyone predict which ids exist. (21 §4.1)
122. **A vouch for a replaced root stays in the owner's list and is shown on no side.** The spec
     said nothing of vouches across a new root. *Why:* every peer would refuse it at `subject`,
     so showing it only costs bytes; dropping it silently would hide from the owner which
     organisations to ask again. Found writing the Python host (step 8a). (12 §10)
123. **The owner's host reads the peer's `vouches` and shows it as `theirs.vouches`.** A side's
     URL is secret to the host and sends no CORS header, so the client could not read the list
     itself; the spec had no way to get it to the screen. The host reads it as it reads `keys`,
     checks the response signature when the held key set lists a `card` host key, and keeps
     at most 24 compact JWSs of at most 2,048 bytes; it does not check the chains. `check.py`
     learned that a nested member may be a list (`LISTS_NESTED`). Found writing the client
     (step 9); fixed in all three hosts with a suite test, `test_theirs_vouches`. (21 §5.2; 12 §7)
124. **The client keeps private keys in IndexedDB, one record per account and one per
     organisation root, every key a non-extractable CryptoKey.** The phrase is never stored.
     *Why:* the browser can use the keys and nothing, the page included, can read them back.
125. **"Keep the root on this device" starts checked.** *Why:* without it, adding a device or
     revoking one asks for the phrase again; a person who wants the root only on paper unticks
     it. (20 §4, §5)
126. **The client lists its host's key for 365 days, and lists it afresh at a publish when it is
     missing or ends within 30 days.** *Why:* the spec caps it at 366; a year leaves a day
     spare, and any publish in the last month renews it. (20 §6)
127. **The last key set seen for a contact is kept in the browser (`localStorage`, per account
     and connection), and the change from it is shown until the reader accepts it.** *Why:* "new device", "revoked
     device" and "conflict" are about what this reader last saw, which the host does not know.
     (20 §8.3)
128. **A vouch's check, organisation file included, is cached for an hour.** *Why:* it matches the
     file's own cache (101) and keeps a contact list from fetching every domain on each draw.
129. **The `k` from an in-person QR code is kept per connection until the key set arrives, then
     compared once.** Equal: the client posts `verify` with `in-person`. Not equal: the alarm,
     and nothing is posted. (20 §10.1)
130. **Recovery refuses a phrase whose root is not the published one ("Wrong phrase").** *Why:* a
     mistyped phrase that happens to checksum would otherwise publish a new root and ask every
     contact to verify again.
131. **The client never sends `new-root`.** *Why:* a new root costs every contact a new
     verification; this client has no screen that asks for that on purpose, so it cannot happen
     by accident. The publish function takes the flag for a later screen.

### 2026-11-30 Step 10: messages

132. **Three documents: 30 messages, 31 contact form, 32 delivery.** *Why:* the inbox and the
     message are peer protocol; the form is a public page with no peer; push and the stream run
     only between a host and its owner's devices. Each can be read alone.
133. **A message is a signed payload of its own `type`, `message`, not a statement.** *Why:* 22
     refuses a payload of the wrong type, so a message cannot be passed off as a statement, nor a
     statement as a message. (22 §3; 30 §4.2)
134. **Its content type is `kind`, not `type`.** *Why:* `type` is already the payload's type
     (`message`). Unknown kinds of the form `^[a-z][a-z0-9-]{0,31}$` pass a reader and show as
     "cannot show", so level 4 can add kinds. (30 §4.2)
135. **The policy members are `may-send`, `kinds`, `urgency`.** *Why:* `may` is already a host
     key member with another meaning (20 §7.1), and `types` would read as resource types.
     (30 §2.1)
136. **`text` is always in `kinds`, and `retract` is always allowed and never listed.** *Why:*
     text is the floor the brief names; a retract only hides what the sender already sent, and
     refusing it would keep a message the sender wants withdrawn. (30 §2.1)
137. **A new view's policy is `may-send` true, `kinds` `["text"]`, `urgency` `digest`; views
     that exist when a host comes to level 3 get the same.** *Why:* contacts can write by
     default, as with a phone number, but nobody can interrupt until the owner says so, and no
     file arrives unasked. (12 §5; 30 §2.1)
138. **A policy change makes the host post `changed` to the peer.** *Why:* the peer's host reads
     the inbox when it fetches the side; `changed` already means "fetch me again". No new
     notice is needed. (30 §2.1)
139. **The inbox is a resource of its own at a link `inbox` on the side, not a member of the
     side.** *Why:* the side reads the same to a level 2 peer, and the policy can change without
     changing the card or its ETag. While not shown its URL answers `404`; after `end`, `410`.
     (30 §3)
140. **The inbox's `200` is signed as a side's is.** *Why:* its fields say whether to seal; a
     forged inbox that offered plain `text` would be a downgrade. (20 §9.4; 30 §3)
141. **The inbox answers `202`, and a row for it is added to 00 §7.** *Why:* the brief says
     "delivered" means `202`; the host has stored it, not shown it. (00 §7; 30 §5)
142. **The id is 22 to 64 characters of base64url's alphabet; the same id with the same body is
     `202` again, with another body `409`.** *Why:* 16 random bytes are 22 characters; a retry
     after a lost answer must not make a second message, and a different body under one id is a
     bug or an attack. (30 §4.1, §5)
143. **`422` checks in a fixed order: id, kind, urgency, then the keyed or the plain checks.**
     *Why:* hosts must agree on which error a body with two faults gets, or the suite cannot test
     it. (30 §5)
144. **The `kind` travels outside the seal as well as inside, and the client refuses a message
     whose two kinds differ.** *Why:* the host must apply the policy without opening the seal;
     the client's check stops a sender slipping a request in as a text. The same for `id`, so a
     retract cannot be turned against another message. (30 §5, §6)
145. **The client reads a sealed message with the key set of this connection's peer only.**
     *Why:* a message signed by someone else and resealed is not from this contact, though it
     opens. (30 §6)
146. **A file is sealed apart, in a file box `{iv, ct}` under a file key that sits in the signed
     message with the file's size and SHA-256.** AES-128-GCM, associated data `htidp file`.
     *Why:* a signed payload is at most 16,382 bytes (22 §4.4); the hash in the signed message
     makes the box as good as signed; the host stores the box without touching the seal.
     (30 §4.3)
147. **Files only on keyed connections.** *Why:* a plain file would have a host hold and serve a
     stranger's bytes in clear. (30 §4.3)
148. **Caps: text 2,000 code points; 32 wraps; a file 1,048,576 bytes; an inbox body 1,500,000
     bytes.** *Why:* 2,000 is a statement's cap. 32 wraps is two people's devices with room; 23
     allows 64. A file box at the cap is 1,398,156 bytes and the whole post 1,425,523, which fits
     a Cloudflare D1 row (2,000,000 bytes) with room. Computed in vectors/message.json. (30 §7)
149. **Delivery has a third state, `failed`, with `reason`: the peer's status in decimal, or
     `timeout`.** *Why:* without it a message refused for good shows `sent` for ever. (30 §8)
150. **`401`, `429`, `5xx` and no answer are retried, with growing gaps, for 7 days; every other
     status fails at once, and the host refetches the side and inbox.** *Why:* those four can
     clear by themselves; the others will not, and the refetch shows the owner what the peer now
     allows. Ending a connection fails what is still `sent`, with `410`. (30 §8)
151. **A request for card details holds 1 to 12 card properties in `fields`; the flow is left to
     13.** *Why:* the brief fixes the shape now and the answer at level 4. (30 §9)
152. **The conversation is a page of the newest 50 messages, oldest first, with `earlier` and
     `later` links and an `ETag`.** *Why:* clients build no URLs (00 §3), so `since` would be a
     URL the client makes; a link the host makes does the same job. 50 sealed messages at the
     caps are 1,362,000 bytes. (12 §12)
153. **Conversation items are whole, not summaries.** *Why:* a message has nothing that grows,
     and the client must open each one to show it. (12 §12)
154. **The file box is not in the conversation; a message links to it as `file`, served as
     JSON with a fixed `ETag`.** *Why:* 50 files of a megabyte would make a page of 70 MB. (12
     §12)
155. **The owner's `send` is on the conversation and mirrors the peer's inbox fields.** *Why:*
     the owner's client then offers only what the peer allows and seals exactly when the peer
     asks for `sealed`. Its host checks the post as the peer would, and also that a wrap is for a
     device of the peer, so a client error fails at home and not after 7 days. (12 §12)
156. **The connection's policy is `view` or `own`; `policy` with `use-view` goes back to the
     view's.** *Why:* the brief asks for a default per view and a choice per connection; the
     owner needs to see which is in force and to undo an override. (12 §7)
157. **Blocking is `may-send` false.** *Why:* the brief says blocking is removing the link, and
     that is what false does. (12 §7; 30 §3)
158. **The contact form is off until turned on; its URL holds a 128-bit secret; `renew` makes
     the old URL `410`, and off makes it `404`.** *Why:* a printed URL will reach people the owner
     did not mean; `renew` shuts them out without closing the form. (31 §2)
159. **The form asks name, message, and at least one of tel and email.** *Why:* a note with no
     way to answer it is not a request to connect. (31 §3)
160. **Send answers `204` to JSON and `303` to `/sent` for HTML; the sent page is the same for
     every sender.** *Why:* a plain page needs somewhere to land, and it must not tell a stranger
     whether the owner exists or reads notes. (31 §4)
161. **Requests are held to 500; when full, `send` answers `429`.** *Why:* dropping the oldest
     would let a flood wash out the notes that matter. (31 §5)
162. **`invite` on a request makes an invite with one use, the default expiry and no review,
     and removes the request.** *Why:* the owner already read the note; review would ask twice.
     The host sends nothing; the owner's client offers the URL to the number or address given.
     (31 §5)
163. **Limits: 3 notes an hour from one address, 50 a day for one form.** *Why:* enough for a
     real person to retry, small enough that a flood fills slowly. (31 §6)
164. **Contact form notes are never pushed; only the event stream carries a count.** *Why:* the
     brief makes them always `hold`. (31 §4; 32 §2)
165. **Push subscriptions are held whole, at most 20; the 21st gets `409`; an endpoint already
     held replaces its subscription.** *Why:* 20 is more devices than a person has; a browser
     that subscribes again gives the same endpoint. (32 §1)
166. **One VAPID key per host.** *Why:* RFC 8292 ties a subscription to the key it was made
     with; a key per account adds nothing the push service could not already link by endpoint.
     (32 §1)
167. **A notice names the connection by the owner's own id and the message by `seq`.** *Why:*
     the push service then sees no secret URL, no digest and no name. (32 §2)
168. **Push headers: `TTL` 86400, `Urgency` `high` for interrupt and `normal` for digest; one
     record of 4,096 with no padding.** *Why:* a phone off overnight still learns in the
     morning; RFC 8030's urgency lets a phone in power saving wait for digests. (32 §2.1)
169. **The stream also carries notices for what the owner sent from another device and for
     delivery changes, at `hold`.** *Why:* a second open device must update its view; they are
     never pushed. (32 §2)
170. **Digest times are whole hours, 1 to 4, in an IANA zone; a new owner has `18:00` UTC.**
     *Why:* the brief says "a few a day"; whole hours keep the host waking once an hour at most.
     An owner who wants no digest pushes sets their policies to `hold`. (32 §3)
171. **The stream is Server-Sent Events that the host may end at any time; a host that cannot
     hold a response open answers the same format after up to 25 seconds.** *Why:* the brief
     asks for one format all three hosts can serve; this is one, and a client reads both the
     same way. It carries no history: a client refetches with `If-None-Match` when it opens.
     (32 §4)
172. **Export carries no messages, policies, requests or push subscriptions.** *Why:* sealed
     messages are useless without the keys, and a move already starts each conversation afresh;
     adding them to export is a later step if wanted. (12 §12)

### 2026-11-30 Step 11a: what the first level 3 host found

173. **A development host takes a push endpoint that is `http` to a loopback address.** The
     schemas for `owner-pushes_add` and `owner-push` allow `http` and say so. *Why:* the suite
     must stand in for the push service and can only listen on loopback; 00 §11 already lets a
     development host fetch loopback. A production host still answers `422` to anything but
     `https`. (32 §1; hosts/README)
174. **The contact form's limits stay on in development, counted per form URL and client
     address.** *Why:* hosts/README lets a development host lift its rate limits so the suite
     never meets a `429`, but 31 §6 is a MUST the suite has to test. Counting per form URL means
     `renew` gives a fresh count, which is what lets one test run start clean. Only notes that are
     taken count; a `422` does not. (31 §6)
175. **A host fetches the peer's inbox after every `200` of the side, and again after a `304`.**
     *Why:* the inbox's fields turn on whether the peer's host holds this owner's key set, which
     the side does not show, so an unchanged side can hide a changed inbox. One more GET of a
     small resource, signed and conditional, is cheap. (30 §3)
176. **A side's `ETag` includes the level 3 state: whether the inbox link is shown.** *Why:* a
     policy change adds or drops the `inbox` link without touching the card; a side whose tag did
     not move would answer `304` and the peer would never learn. (30 §2.1, §3)
177. **The secret-URL headers (`Cache-Control: private, no-cache`, `Referrer-Policy:
     no-referrer`, `X-Robots-Tag: noindex`) apply to `/f/`, the contact form, as to `/c/` and
     `/i/`.** *Why:* the form's URL holds a secret the owner can renew; a referrer would leak it
     as it would a side's, and an owner who wants it found puts it on their own page. (31 §2;
     00 §10)
178. **The contact form's `send` returns nothing that names the note: `204`, or `303` to
     `<form>/sent`, a page the same for every sender.** *Why:* 31 §4; a request id or a count in
     the answer would tell a stranger how busy the owner's form is. (31 §4)
179. **An inbox takes a JSON body, and also a form body with the same fields (`sealed` and `file`
     as JSON strings).** *Why:* 00 §5 says every action takes both; host-to-host posts are JSON in
     practice. Anything else is `415`. (30 §5)
180. **Delivery retries start 5 seconds after the first failure and double, up to an hour,
     until the 7 days of 30 §8 are up.** *Why:* the first retry should catch a peer that blinked;
     doubling keeps a dead peer from costing much. `Retry-After` on a `429` wins, capped at an
     hour. (30 §8)
181. **A GET of `events` without `Accept: text/event-stream` answers `200 text/plain` at once.
     With it, the Python host sends `retry: 1000`, then each notice, a comment line every 15
     seconds, and ends the response after 25 seconds (`HTIDP_EVENTS_WAIT`).** *Why:* 32 §4 lets
     the host choose; 15 seconds is well inside the 30 a proxy needs, and ending at 25 makes the
     Python host behave as the Workers host must, so one client path is tested. (32 §4)

### 2026-11-30 Step 12: what the level 3 client found

182. **A connection summary carries `last-message` (`seq`, `at`, `direction`) and the
     connection's `messages` link.** *Why:* the Messages tab lists conversations newest first
     with the time of the last message; without these it needs a GET of every conversation on
     every poll. A change of `delivery` alone leaves the summary as it was, so the list's `ETag`
     does not churn while messages go out. All three hosts carry it, and the suite checks it.
     (12 §7)
183. **A retracted message shows "Retracted", not "withdrawn".** *Why:* the button that sends a
     retract says "Retract"; the word on the other side should be the same one. (30 §4.4)
184. **Unread is kept by the client: the highest `seq` read, per account and connection, in
     the browser's local storage.** A conversation is unread when its `last-message` is `in` and
     newer than that. *Why:* 30 leaves read state out of the protocol, and a host that tracked it
     would need a write on every open. A second device shows the conversation unread again.
     (30 §6)
185. **A send is kept, body and all, until the host answers; a retry after a network error posts
     the same bytes.** It is kept in memory, so a reload loses it. *Why:* 30 §5 makes the same id
     with another body a `409`, and a sealed body made twice is never the same bytes. (30 §5;
     12 §11)
186. **The service worker names the sender from a copy of the account's contact names kept in
     IndexedDB, for one account per browser: the one that last turned push on.** A notice for
     another account, or for a connection not in the copy, says "New message". *Why:* the push
     carries only a connection id, and a worker cannot read the page's cache or token.
     (32 §2.1)
187. **The client refetches what it shows each time the event stream opens, and on each
     notice; the 15 second poll carries on beside it.** *Why:* 32 §4 sends no history, so a
     notice that fell between two openings is found only by a fetch. (32 §4)
188. **A view's message policy is set in the same sheet as its name, and posted after it.** A
     contact's policy starts as "Use the view's"; turning that off copies the view's values so
     nothing changes until the owner changes something. Blocking is "May send" off, with no
     word to the peer. (30 §2.1; 12 §7)

### 2026-11-30 Step 13: level 4 calls and data

189. **A signal is a `message` of kind `signal`, with `call`, `step`, and `sdp`, `media` or
     `seconds` as the step needs.** *Why:* a new payload type would need a new reader in every
     client; as a kind it rides on 30's seal, inbox, delivery and conversation unchanged, and a
     level 3 client already shows an unknown kind as one it cannot show. (40 §3)
190. **Each signal has its own `id`, and `to` holds exactly one root.** *Why:* the id is what
     makes a retry the same message at the host (30 §5); the call id ties a call's signals
     together. A call is between two people, so one root. (40 §3)
191. **Five steps: `offer`, `answer`, `hangup`, `decline`, `busy`. `media` is a list from
     `audio`, `video` and `data`, always with `data`, and must match the offer's `m=` lines.**
     *Why:* the five are what a phone shows; there is no "ringing" step, since sending one would
     double the traffic through two hosts to say what the caller can assume. `data` always,
     because 41 needs the channel in every call. The match stops an offer that says "data only"
     from opening a camera stream. (40 §3, §4)
192. **The SDP is printable ASCII with CR LF line ends, no `"` or `\`, starts `v=0`, is at most
     8,192 characters, and has an `a=fingerprint:sha-256` line; it goes to the browser
     unchanged.** *Why:* this is what every browser writes. Without quotes and backslashes the
     only JSON escapes are CR and LF, so the worst case is computed: 11,468 bytes, inside the
     11,755 an offer at the caps leaves under 16,382 (vectors `size`). The fingerprint is the
     whole point of signing. (40 §4)
193. **No trickle ICE: gather until it ends or 3 seconds pass, then send one offer.** *Why:* the
     brief's "few messages"; each trickled candidate would be a sealed message through two hosts
     and perhaps a push. 3 seconds covers STUN on any network that will work at all. (40 §4)
194. **The offer goes at `interrupt` when offered, else the highest offered; every other step at
     `hold`.** *Why:* only the offer needs to wake anyone. The devices that care about an answer
     or hangup are awake with a stream open (32 §4). (40 §6)
195. **A client rings only for an offer at `interrupt`, fresh, while not in a call; otherwise it
     shows a missed call.** *Why:* the brief's rule that ringing needs `interrupt`, and a ringing
     phone for a call a minute old helps no one. (40 §8)
196. **Fresh is within 60 seconds of `signed`, either way, by the device's clock; a stale offer
     is a missed call, not a refusal.** *Why:* the host cannot read `signed`, so staleness can
     only be the client's call; and a late offer is still a true record that someone called. (40
     §8)
197. **The sender's host tries a signal for 60 seconds from storing it (tries at 0, 5, 15, 35
     seconds by decision 180's gaps), then marks it `failed`, `timeout`.** *Why:* a call that
     cannot be set up in a minute is not worth setting up late; 30 §8's 7 days would ring a phone
     tomorrow. (40 §6)
198. **A level 4 host adds `kind` to a one-message notice; a signal's push has `TTL` 60.**
     *Why:* a phone woken by a push must know it is a call before the app opens, to ring; the
     kind is outside the seal already, so the push service learns nothing the host did not
     already know. TTL 60 so that a phone that was off is not woken for a call long over. (32 §2,
     §2.1)
199. **A host posts a connection's signals one at a time in `seq` order (MUST, where 30 §8 says
     SHOULD for messages); the first answer, decline or busy by `seq` wins.** *Why:* an answer
     must not overtake its offer, nor a hangup its answer. `seq` at the caller's host is the one
     order both of the caller's devices agree on. (40 §6, §7)
200. **A device acts on an answer only when the offer's JWS header `kid` is its own.** *Why:* the
     caller's other devices hold the same conversation and see the answer too; only the device
     that holds the matching `RTCPeerConnection` can use it. (40 §7)
201. **Glare: the lower `call` id wins, comparing the strings in ASCII order. The loser hangs up
     its own call with `seconds` 0 and answers the other without ringing.** *Why:* both sides
     can decide alone and agree, with no extra message. Strings, not decoded bytes, so no reader
     must decode to compare; the vectors hold a pair where the two orders differ. (40 §7)
202. **A device already in a call SHOULD answer a new offer with `busy`.** *Why:* the caller
     learns at once instead of after 60 seconds. SHOULD, because a client may choose to offer
     call waiting. (40 §7)
203. **`seconds` is whole seconds connected, 0 to 2^53 − 1, required on a hangup; the call log
     is built by the client from the signals, and the host adds no member.** *Why:* the host
     cannot read the steps. A length the client reports is the brief's "as the clients report
     it". 2^53 − 1 is the largest integer every JSON reader holds exactly. (40 §3, §11)
204. **Companion mode is `media` `["data"]`.** *Why:* the brief's "same setup, same permission";
     one member says it, and the callee sees before answering that no camera will open. (40 §8)
205. **No group calls.** *Why:* a call is two devices; group media needs a server that mixes or
     forwards, which no host here runs. (40 §1)
206. **`reply` has `replies` (the request's id) and `properties`, shaped as a card's properties,
     holding only what the request asked: 1 to 12 properties of 1 to 10 values each, and an
     optional `text`. A reply to an unknown request, or with a property not asked, is refused
     `reply`. No empty reply.** *Why:* the shapes of 11 already have readers in every client.
     Limiting to what was asked keeps a reply from becoming a way to push a card at someone;
     `share` does that. An empty reply says nothing a text could not. (41 §5)
207. **`reply` needs no policy entry: a level 4 inbox takes it on every keyed connection and
     offers it there. Not keyed, there is no reply.** *Why:* as `retract`, whoever may send may
     answer what they were asked. Unkeyed, the values would cross two hosts in clear; the level 3
     answer (`share` or a text) stays. (40 §5; 41 §5)
208. **`signal` joins the `kinds` options on a level 4 host, and the inbox offers it only on a
     keyed connection. Step 2 of the host's `422` checks becomes: not in `kinds`, not `retract`,
     not `reply` on a keyed connection; or `signal` or `reply` on one that is not keyed.**
     *Why:* the brief's permission rule. A plain signal on a keyed connection still passes step 2
     and fails step 4, as any plain message does there. (30 §5; 40 §5)
209. **`ice-servers` is an owner resource of type `owner-ice-servers`: a list of `{urls,
     username, credential}` and an `expires` time, with links `self` and `owner`, no actions,
     and `Cache-Control: no-store`.** *Why:* the members are the browser's `RTCIceServer`, so the
     client passes the list on untouched. No caching, because it holds a live credential. (40 §9;
     12 §2)
210. **The username is `<unix expiry>:<id>`; the credential is padded standard base64 of
     HMAC-SHA1 keyed with the secret's UTF-8 bytes over the username's ASCII bytes; the id is
     an opaque `[A-Za-z0-9_-]{1,64}` per account.** *Why:* that is the scheme of
     draft-uberti-behave-turn-rest-00 §2.2 and coturn's `use-auth-secret` (both fetched
     2026-11-30). An opaque id so the relay's logs name no person. (40 §9)
211. **Credentials live 86,400 seconds; the client fetches them at each call.** *Why:* the
     draft's suggested lifetime, and the one Cloudflare's example uses. Fetching per call means
     no client keeps a stale one. (40 §9)
212. **Nothing configured: an empty list and no `expires`. On Cloudflare the host calls its
     `generate-ice-servers` API with `ttl` 86400 and drops the port 53 URLs.** *Why:* the brief's
     "no third-party requests unless configured". Cloudflare does not document the shared-secret
     scheme (change 23), and its docs say browsers block port 53. (40 §9)
213. **The data channel is labelled `htidp`, ordered and reliable, made by the caller before the
     offer, not pre-negotiated. Other channels are closed.** *Why:* made before the offer so the
     offer's SDP has the application section; one channel so a file's chunks stay in order with
     its header. (41 §2)
214. **A text frame is one compact JWS of at most 16,382 bytes; a binary frame is a file chunk of
     at most 16,384 bytes.** *Why:* a JWS is already a string with its own framing, and is the
     very bytes the inbox seals, so nothing wraps it. 16 KiB is the message size every browser
     carries without splitting. (41 §2)
215. **A channel payload is the same signed message as in the inbox, not sealed, and read by 22
     §6 with the opener's root in `to`; an id already shown is ignored.** *Why:* the brief's
     "either path carries the same bytes". DTLS already gives the secrecy, and the signed SDPs
     tie it to the device. A first draft added a `call` member to bind each frame to its call;
     that made channel bytes differ from inbox bytes, and the `to` check plus DTLS already keep
     a frame to the two people in the call. (41 §3)
216. **A channel file has no `key`, may be up to 64 MiB, and is followed by ceil(size / 16,384)
     binary frames, checked by size and hash; one file at a time, texts may come between.**
     *Why:* there is no box to open, so no key; the host's row limit that capped inbox files at
     1 MiB does not apply. One at a time so chunks need no file id. (41 §4)
217. **On the channel only `text`, `file`, `request` and `reply` are read; `signal` and `retract`
     are ignored.** *Why:* signals must go through the inbox where the other devices see them;
     a retract cannot take back what was on a screen. (41 §3)
218. **The channel has no version.** *Why:* a client knows its peer is level 4 from the inbox's
     options, and new kinds are ignored by old readers. (41 §2)
219. **A channel payload has its own schema, `channel-message.json`; `message.json` is unchanged.**
     The channel schema refers to `message.json` for every member but `file`, whose `key` is
     forbidden and whose `size` may be up to 67,108,864. *Why:* a level 3 host validating against
     `message.json` must still refuse an inbox file without a key. A first draft loosened
     `message.json` to cover both, which let a keyless inbox file through the schema. (41 §4)

### 2026-11-30 Step 14a: what the first level 4 host found

220. **The host profile has a dev clock: with `HTIDP_DEV=1`, `POST <base>/dev/clock` with
     `{"advance": seconds}` (0 to 604,800) moves the host's time forward and answers `200` with
     `{"now": ...}` and `Cache-Control: no-store`; without `HTIDP_DEV` it is `404`.** *Why:* the
     suite must test the 60 seconds of a signal (40 §6) on a real host without waiting a minute
     per run, and a host's clock is the one thing a black-box test cannot reach. Forward only,
     so time never runs back on stored rows; a test moves it by 60 seconds in all, well inside the
     300-second window of signed requests (20 §9.4), and moves it last. (hosts/README.md)
221. **A sender's host keeps two lanes per connection: signals in one, every other kind in the
     other. Each lane goes in `seq` order, one at a time, and neither waits on the other.** *Why:*
     40 §6 orders a connection's signals among themselves; 30 §8 asks only that a host SHOULD
     keep `seq` order. One lane for both would let a text stuck on its 7-day retry hold up a call
     for a week, and a call that waited behind it would fail at 60 seconds without one try. A
     signal and a text are never about each other, so nothing is lost by letting them pass. (40
     §6; 30 §8)
222. **A host may keep an account's `ice-servers` list and give it again until half its life is
     gone; it reads Cloudflare's `iceServers` as one object or a list.** *Why:* the two forms of
     the page must agree (00 §4), which a fresh credential per request breaks, and a remote API
     should not be asked on every read. Half the life leaves a client at least 12 hours of use.
     Cloudflare's documentation has shown both shapes. (40 §9)
223. **`ice-servers` is the one owner resource with `Cache-Control: no-store` instead of `private,
     no-cache`.** *Why:* it holds a live credential, which no cache, even the browser's, should
     keep. 12 §1 now names it as the one exception. (40 §9; 12 §1)

### 2026-11-30 Step 14b: what the Workers host found

224. **A host posts `changed` when its inbox's `send` offer changes, not only when the side does;
     the peer reads the inbox again after a `304` of the side.** The usual case is a host first
     holding the peer's key set, which turns the offer from plain to sealed. Each host keeps
     "keyed" in the hash of what the peer was last told, outside the side's ETag. *Why:* the
     offer follows whether the connection is keyed (30 §3), and nothing told the peer, so a peer
     that read the inbox a moment before held the plain form until its next scheduled fetch, up
     to the side's `max-age`. The suite worked around it with a `refresh` on both sides. Keeping
     the side's ETag as it was means a peer that has not changed answers `304` as before; the
     inbox's own ETag carries the change. (30 §3; 10 §5.1)

### 2026-11-30 Step 15: what the level 4 client found

225. **The client looks for calls when the host tells it to, and every 3 seconds while a call is
     ringing or being set up.** It reads the newest page of a conversation on a `notice` of kind
     `signal` (or with no kind), on opening the event stream for conversations whose last message
     is under 120 seconds old, and on `#/call/<id>`, where the push for an offer opens. *Why:* the
     event stream carries no message body, and a dropped stream would otherwise leave an answer or
     a hangup unseen until the user moved. The 3-second read stops when the call connects or ends.
     (40 §8; 31 §4)
226. **The device sends `busy` only for an offer that is fresh and at `interrupt`.** A stale offer,
     or one at a lower urgency, is logged as missed and answered with nothing. A second offer
     while a call is being made, set up or held is `busy`; one that comes while another rings is
     logged as missed. *Why:* `busy` tells the caller someone is there
     and occupied; saying so to an offer that never rang would tell more than the policy allowed.
     (40 §7, §8)
227. **The call screen is one overlay outside the routed view.** Moving between screens keeps the
     call; the overlay closes 2.5 seconds after the call ends, showing how it ended. A sheet opened
     during a call (the reply form) is a modal dialog, so it stands above the overlay.
228. **The call log is one entry per call, built from its signals**: answered with the longest
     `seconds` of any hangup, declined, busy, missed, or no answer. A refused signal is shown as
     "Call not opened" with the reason ("not a valid call"). An offer older than 60 seconds when
     first read is missed, never rung. (40 §7, §10)
229. **Card details received in a reply are kept as notes on the contact, in this browser.**
     "Add to contact" writes them to local storage under the account and connection; the contact
     screen shows them under "Notes" with Remove. *Why:* the peer's card at the host is theirs to
     change, and the brief says local notes. A second device does not see them. (41 §5)
     *Superseded by 239.*
230. **"Send my details" answers a request; there is no unasked send.** On the channel the button
     sits on a received request. "Ask for address" asks for `adr` only; other properties are asked
     through the inbox's "Ask for card details". *Why:* `reply` must name a request it answers
     (41 §5), and one button per common case keeps the strip short.
231. **Out-going requests are matched from the pages loaded.** A reply whose request is older than
     the pages the conversation has loaded shows as "answers nothing asked" until more are loaded.
232. **The contact's `tel` quick link reads "Phone",** to stand apart from the "Call" button, which
     is a call through the hosts.
233. **The browser flow runs Chromium with a fake camera and microphone, mDNS host candidates
     turned off, and autoplay allowed.** Two browser contexts on one machine then connect by
     their host candidates with no STUN or TURN server. *Why:* the test may contact no outside
     server, and with mDNS names the two contexts cannot resolve each other.
234. **The Call buttons show only when both leaves are given: their inbox offers `signal`, and my
     own policy for them lists it.** A device that is rung but whose own host would refuse its
     answer (the caller's inbox does not offer `signal`) does not ring; the offer is logged as
     missed. *Why:* the answer, decline and hangup are signals posted to the caller's inbox, which
     takes them only when the caller's policy lists `signal` (40 §5). The first flow run met
     this: Bob's answer was refused with `422` and Alice's call never connected. (40 §5, §6)

### 2026-12-09 Step 16a: what the client's call tests found

235. **An offer the peer's host would not take ends the call where it was made, and the call is
     logged "Not opened" with the reason.** The caller's screen shows "Not opened · 422 refused"
     (or 404, 409, 410, 413, timeout) as soon as its own host marks the offer's delivery `failed`,
     and the conversation's entry says the same, carrying the code. A signal's `timeout` reads "no
     answer in 60 seconds", since a signal is tried for 60 seconds, not the 7 days of a message.
     *Why:* read from the code while writing the refused-signal test: the screen would have said
     "Calling" until the 60-second ring ran out and then "No answer", blaming the peer for a refusal
     the caller's own host already knew of. The flow test makes the case with a peer host that has
     turned calls off but whose `changed` is refused as outside the 300-second window, so the
     caller's host still offers the button. (30 §8, 40 §6)
236. **Glare is read back from the conversation, not only on the device that saw it.** A call that
     lost to glare (40 §7: the other side's offer for a lower call id, signed within 60 seconds
     before this offer and before its hangup, and not already ended when this offer was made) is
     not an entry of its own in the conversation; the call that won is. A device of the losing
     side that did not make the call does not ring for the losing offer. The device that lost
     sends its `hangup` only once its offer has gone; if it loses while the offer is still on its
     way, it sends the offer's hangup right after. The losing device answers the winning offer at
     any urgency, as 40 §7 has no urgency in it. *Why:* read from the code before the glare test
     was written, the losing call would show twice: as a missed call at Bob's other device, which
     rang for an offer about to be hung up, and as a "Cancelled" entry in both logs. Every device
     reads the same signals, so the rule is a pure function (`lostTo` in `client/js/signal.js`) the
     vectors test. The urgency rule came from the first glare run: the client had asked for
     `interrupt`, so Alice, whose policy takes Bob's posts at a lower urgency, sat on "Calling"
     while Bob's device kept its own call. (40 §7)
237. **The flow test opens a call from a push without a real click on the notification.** It
     delivers the push to the service worker through DevTools with the app closed, reads the
     notification's title, then fires a synthetic `notificationclick` in the worker with
     `clients.openWindow` replaced to record the address, and opens that address in a new tab as
     Chromium would. *Why:* DevTools has no command to click a notification, and Chromium refuses
     `openWindow` from an event the script made ("Not allowed to open a window"). The worker's own
     handler still chooses the address; only the window's opening is the test's.

### 2026-12-09 Step 16b: what the Workers host's relay tests found

238. **Cloudflare's API has not answered when the request fails, the status is other than 200 or
     201, the body is not JSON, or the body has no `iceServers` that is an object or a list. The
     host then answers `200` with the rest of its list (STUN, a shared-secret relay) and keeps
     none of it, so the next read asks Cloudflare again.** An `iceServers` that is an empty list,
     or whose servers are all left out, is an answer and is kept. *Why:* 40 §9 said nothing of a
     failure. All three hosts already left Cloudflare out and kept nothing on a network error or a
     bad status, but read a `201` of `{}` or `{"iceServers": "x"}` as an empty answer and held a
     list without Cloudflare's relay for 12 hours (222). A unit test of the Workers host found it;
     the three hosts now agree. An error is not passed to the owner: the call can still connect on
     one network, and a `502` would stop the client from trying. (40 §9)

### 2026-12-09 Step 16c: notes kept by the owner's host

239. **Notes on a contact live at the owner's host, as `notes` on the owner connection. This
     supersedes 229.** *Why:* a note kept in one browser is lost to the owner's other devices
     and to a move; the host already holds everything else the owner keeps about the other
     person, such as `petname`. (12 §7, 41 §5)
240. **A note is a nested resource, `owner-note`, shaped as a card entry: `property`, `value`
     (an object of parts for `adr`), `label?`, plus `from?` and `at`. Its checks and limits are an
     entry's. `from` is checked for the form of a message id only.** *Why:* the values come from
     a reply's card fields, which are entries' (11); a reply that came over the data channel
     never reached the host, so there is nothing to look it up in. The host sets `at`; ids are
     never reused (00 §13). (12 §7)
241. **`notes` is absent while there are none, as `was` is.** *Why:* every connection that
     exists has none, and the examples and pages of all of them stay as they were. (12 §7)
242. **Notes are the owner's alone. Adding, changing or removing one changes no side, no `ETag` of
     a side, and posts no `changed`. The connection summary does not carry them.** *Why:* they
     are what I think of you; a peer that could read them, or see that they changed, would learn
     it. (12 §7)
243. **At most 100 notes on a connection; the 101st is `409`, as a ninth vouch is, and a bad field
     is `422` before that. The host keeps a note that repeats one it holds.** *Why:* the bound keeps the page and the export small; a
     second reply with the same value is the client's to skip, as 41 §5 lets a person change
     their mind. (12 §7)
244. **`add-note` is shown unless the connection has been forwarded, so an ended connection takes
     notes, as it takes `rename`. On a forwarded connection notes show no actions and a post
     answers `409`.** *Why:* a forwarded connection is read only except for its name and its
     removal (12 §8); an ended one is still someone I knew. (12 §7)
245. **Export carries each connection's notes, with their ids, `from` and `at`; import checks them
     as `add-note` does and keeps them. This amends 172.** *Why:* a move should not lose what the
     owner wrote down; 172 left out what the keys or the peer would rebuild, and notes are
     neither. (12 §8)
246. **On start the client posts any notes left under the old local-storage key to the host, one
     at a time, and removes the key once all have gone. A failure leaves the rest for the next
     start (no answer, `401` or a `5xx`). Any other refusal (`422`, or `409` at the limit) drops
     that one note. A connection the host no longer has (`404`) drops its key; a forwarded one,
     which shows no `add-note`, keeps its key. An old `adr` note, kept
     as one line of text, becomes an address with that line as `street-address`. Each note's
     `at` is the host's, not the old one.** *Why:* the brief says once and then removed; the
     old store kept only a flattened address and its own time. (41 §5)

### 2026-12-10 Step 16d: the order of checks on an action not shown, and Refresh in the flow

247. **On the owner interface, a bad field is `422` even where the action is not shown; the
     `409` of an action not shown comes after every field rule, as 00 §7's order puts it. The
     fields checked are the ones the action takes when shown.** This holds for every action of a
     connection and of a note, in every state: on a forwarded connection, `add-note` with a bad
     `property` is `422` and a good one `409`; a note's `update` with an empty `value` is `422`.
     `verify` on a connection whose peer's key set is not held has no fields to check, so it is
     `409`. *Why:* 12 §7 says an action not shown gets `409`, but not before what; 00 §7 says
     `422` comes before `409` unless an action says otherwise, and none does. The Workers and Go
     hosts already read the fields first (the Go code cites 00 §7); the Python host answered
     `409` before reading the body, for every connection and note action. It now reads the
     fields first. The Workers host checked the `add-note` limit before the value, so a bad
     value at 100 notes was `409`, against 243; it now checks the value first. The suite tests
     both. (00 §7, 12 §7)
248. **The flow tests Refresh by the time of the fetch it makes, not by a card the page did not
     yet show.** Once Bob's page shows the phone Alice shared (her host's `changed`, 10 §5.1, has
     been fetched on), the flow waits into the next second, presses Refresh, and waits for the
     page's "Fetched" time to reach the second it was pressed in. *Why:* step 16a removed the
     check that Bob does not see the phone before Refresh: Alice's host can post `changed` and
     Bob's host fetch on it before the check runs. A host stores `fetched` on a `200` or a `304`
     (12 §7, `theirs`), so a Refresh that fetches moves it even when nothing changed, and nothing
     else fetches in that second: the `changed` fetch is done, and the side's `max-age` is far
     longer. No host change. (12 §7)

## Where the brief was changed, and why

The brief is `bearings/steps/01-spec-level-1.md`. In six places the specification does not do
what it says.

1. **A visitor's side under review.** The brief gives a visitor who leaves a card an `active`
   side. With review on, that would hand the card to anyone who chose `leave-card` over
   `connect`. The side is `pending` until approved. (10 §8)
2. **`card` "in place of the three" fields of `leave-card`.** `name` is one of the three and is
   required. `card` replaces `tel` and `email`; `name` stays. (10 §8)
3. **The `308` after a move.** The brief asks the old host to redirect, but gave it no way to
   learn the new URL. The optional `forward` action and the `was` list do that. (12 §8)
4. **Two moves at once.** As the brief words the `moved` check, two people who move in the same
   hour each refuse the other's new side for ever. A side's earlier URLs are accepted. (10 §7)
5. **vCard by `Accept` alone.** A page cannot ask for it. The `vcard` link was added. (11 §7)
6. **`u-email`.** The usual h-card markup parses to `mailto:alice@a.example`. The card uses
   `p-email` and `p-tel`. (11 §2)

Step 4b (`bearings/steps/04b-list-summaries.md`) is changed in two places:

7. **`photo` and `fetched` sit in `theirs`.** The brief puts them on the summary itself, beside
   `links.self`. They describe the other person, and `fetched` was already `theirs.fetched` on
   the connection; at the same paths one client function reads a summary or a whole
   connection. (42; 12 §7)
8. **The summary keeps `side`, `peer` and `was`.** The brief does not list them. Without them a
   client that finds a connection by its side, as the move does, would GET every item. (42;
   12 §7, §8)

Step 7a (`bearings/steps/07a-spec-keys.md`) is changed in two places, and one hazard is named:

9. **`accept` does not carry a key set.** The brief has `connect` and `accept` carry keys.
   `accept` is the owner telling its own host to connect; what carries Alice's key set to Bob is
   her side in the answer to `connect`, by its `keys` link. (71; 20 §8.2)
10. **`forward` is not refused with `401`.** The brief lists it with `changed`, `end` and
    `moved`. It is an owner action behind sign-in, and no peer posts it. (72; 20 §9.3)
11. **The fragment.** The brief puts `#k=` in "the invite link". A level 1 host answers `422`
    to a URL with a fragment, so the fragment goes only in the QR code drawn face to face. (70;
    20 §10.1, §13)

Step 7b (`bearings/steps/07b-spec-vouch-sign-seal.md`) is changed in two places:

12. **366 days, not one year.** The brief caps `until` at "one year after `issued`". A year is
    365 or 366 days by the calendar, and a reader should not need a calendar to check it. (103;
    21 §4.1)
13. **The sealed vector is for three devices, not two.** The brief asks for two recipient
    devices. The sender's own device is in `to` as well, as decision 6 of the brief requires,
    so the vector shows it opening too: Alice's laptop, her new phone, and Bob's phone. (98;
    23 §8)

Step 9 (`bearings/steps/09-client-level2.md`) is changed in two places:

14. **One request off 127.0.0.1.** The brief asks for no request off the box, and also for an
    organisation served at `/.well-known/htidp-org`. The org file must sit on its domain over
    HTTPS, so the browser tests answer `https://acme.example/.well-known/htidp-org` from a
    Playwright route, and the off-box check allows that one URL. Nothing leaves the machine.
15. **The bundle is `<file>.htidp.json`.** The brief names it `.htidp-signed.json`; the spec
    says `.htidp.json` (22 §7), and the spec wins.

Step 10 (`bearings/steps/10-spec-messages.md`) is changed in seven places:

16. **`kind`, not `type`.** The brief calls the content type a `type` in the payload. That name
    is the payload's own type. (134; 30 §4.2)
17. **`may-send` and `kinds`, not `may` and `types`.** `may` already names a host key's
    permissions. (135; 30 §2.1)
18. **A message is not a statement.** The brief puts the content in "the (sealed) statement's
    payload". It is a payload of its own type, so 22's type check keeps the two apart. (133;
    22 §3, 30 §4.2)
19. **Files are sealed apart.** The brief has the file's bytes sealed with the message. A signed
    payload is at most 16,382 bytes; the bytes go in a file box whose key and hash are in the
    signed message. (146; 30 §4.3)
20. **A third delivery state, `failed`.** The brief has `sent` and `delivered`. (149; 30 §8)
21. **`earlier` links, not `since` paging.** Clients build no URLs (00 §3). (152; 12 §12)
22. **The sealed text opens on three devices, not two.** The brief asks for a text sealed to two
    devices. The sender's own device is in `to` as well, so the vector shows it opening too, as
    change 13 did for 23. (30 §12)

The stream is one format, SSE that may end early, rather than SSE with a separate long poll;
the brief allowed either as long as all three hosts can serve it. (171; 32 §4)

Step 13 (`bearings/steps/13-spec-calls.md`) is changed in four places:

23. **Cloudflare's relay takes its API, not the shared secret.** The brief says coturn and
    Cloudflare both accept the shared-secret scheme. Cloudflare's documentation (fetched
    2026-11-30) gives credentials only through its `generate-ice-servers` API and says only that
    its format is "similar to" the draft's. The host calls the API there. (212; 40 §9)
24. **A frame is a compact JWS, not a JSON object.** The brief asks for "one JSON message per
    signed payload". A JSON wrapper around the JWS would add nothing the payload's `kind` does
    not say, and would make the channel's bytes differ from the inbox's. (214; 41 §2)
25. **The offer vector is sealed to three devices, not two.** The brief asks for an offer to two
    devices. The caller's own device is a recipient too, as decided item 4 says, so the vector
    shows Alice's laptop, her new phone and Bob's phone. (40 §14)
26. **A stale offer is not refused.** The brief lists "stale" among refused signals. The host
    cannot read `signed`, and the client keeps a stale offer as a missed call. The vector is a
    client outcome, `missed`, beside the host's refusals. (196; 40 §8)
27. **Step 15: Alice allows calls from Bob too.** The brief's flow has only Bob allow calls from
    Alice. Bob's answer goes to Alice's inbox as a signal, which her host refuses unless her
    policy for Bob lists `signal`, so the flow turns that on as well (234).

## Known to be thin

- A leaked side URL lets its holder read the card, end the connection, and take it over with
  `moved`. It no longer gives the URL of the other side (29). After such a takeover the other
  person's fetches fail and their copy grows old without warning. At level 1 nothing stops
  that. (10 §9) At level 2, once both sides are keyed, `end` and `moved` need the peer's host
  key; the thief can still read the card, since GETs are not refused (77; 20 §9.3, §14).
- A level 1 client that scans an in-person QR code posts its fragment and gets `422` from a level
  1 host. Nothing is made; the plain link works. (70; 20 §13)
- A vouch proves only that whoever controlled the domain at the time vouched. Someone who takes
  the domain, even for an hour, can issue vouches that last up to 366 days; only `revoked`, once
  the domain is back, ends them. (93, 103; 21 §8)
- `revoked` is unsigned and read fresh at most hourly, so a revoked vouch can show for up to an
  hour, and a client offline with a cached file shows it longer. (100, 101)
- A device revoked today fails every signature it ever made, including good ones. There is no
  record of when a key was trusted. (112; 22 §9)
- A reader holding an old key set, given a bundle carrying the same old one, accepts a signature
  from a device the signer has since dropped. (22 §9)
- Sealing has no forward secrecy and is not deniable; `ct` gives away the statement's length.
  (98; 23 §1, §10)
- A sealed payload has no size cap of its own; level 3 caps a sealed message at 32 wraps and
  27,240 bytes. (117, 148)
- Hosts take and show vouches, checking their shape only, as 21 §5.2 says. The client checks
  whole chains (step 9), but only the browser tests serve `/.well-known/htidp-org`, from a
  route; the suite does not.
- The client's sorting of a new key set (lower, same, conflict, higher, new root) is tested
  against spec/vectors/seq.json in `vectors.html`, but the conflict and offered-root alarms
  are not drawn in any browser test or by hand. The QR mismatch alarm in the screenshots is
  made by editing the stored `k`.
- The client seals and opens messages and files, and the browser flow runs a text, a file and a
  retract between two keyed people on three host pairs. It does not draw a "Cannot open"
  message in a browser test; the refusals are tested as vectors in `vectors.html` only.
- The browser flow delivers a push through DevTools to a stubbed subscription, after opening
  the host's real RFC 8291 body itself. No real push service is used, and tapping the
  notification is not tested. (186)
- The service worker names senders for one account per browser. (186)
- A send that fails on the network waits in memory for Retry; a reload loses it, and the
  message is not sent. (185)
- Read state lives in one browser; a second device shows old messages as unread. (184)
- The demo organisation's private root sits in the browser's IndexedDB like a person's. A real
  organisation would keep it off line.
- An account's keys live in one browser. Clearing site data loses the device key, and the
  phrase is the only way back.
- A stolen root lets the thief race the owner on `seq` wherever the thief can publish. Peers see a
  conflict; the only remedy is a new root, which every contact must verify again. (92; 20 §11)
- A host can serve an old key set to a peer that never saw a newer one, and can withhold a new
  one. `seq` catches a replay only once a newer key set has been seen. (20 §8.1, §14)
- The suite's level 2 tests (`test_keys.py`, `test_vouch.py`) run against the Python host only;
  the Workers and Go hosts skip them until steps 8b and 8c. They do not reach: the refetch on an
  unknown `keyid` (at most once a minute, 20 §9.2) other than through a move; a `created` more
  than 300 seconds off; a host key past its `until` on a live connection; and the 7-day repeat
  of an unsigned `moved` after an import made before the publish (20 §12), since that waits a
  minute or more.
- Entries cannot be reordered.
- There are no HTML examples for `owner`, `owner-views`, `owner-invites` or the problem page. The checker's vCard reader handles the properties of 11 §7 only, and does
  not check parameter order or case beyond what it reads.
- How an owner signs in is left to the host.
- Level 3 runs on the Python host only (step 11a). The Workers and Go hosts skip the suite's
  level 3 tests (`test_messages.py`, `test_contact_form.py`, `test_delivery.py`) until steps 11b
  and 11c, so nothing in 30 to 32 has met a second host yet. The suite does not reach: the 7-day
  give-up and its `timeout` reason; digest pushes at a digest hour, which would mean waiting for
  one (the Python host's own tests move its clock instead); a push service answering `404` or
  `410`; a peer that does not answer at all (the retry test uses a `503`); the 500-request cap
  and the 50-a-day form limit; a `401` from the peer and the refetch
  of its keys; a body near the 1,500,000-byte cap.
- Messages have no forward secrecy and no padding. Hosts see who writes to whom, when, the kind,
  the urgency and the size. (30 §1, §11)
- A page of 50 sealed messages at the caps is 1,362,000 bytes. Real messages are far smaller,
  but a host that serves the cap serves that. (152)
- Inbox storage per connection has no cap, and the owner cannot delete a message. A contact
  with `may-send` can fill the store until the owner blocks them.
- A level 3 host on Workers must poll its store to feed the event stream; nothing in the spec
  helps it. (171)
- The VAPID JWT has no vector: ES256 signatures are random. The push vector covers the RFC 8291
  encryption only.
- At level 3 a request is shown and answered by hand; level 4 adds `reply` (206). A level 3
  client under a level 4 host shows `signal` and `reply` as messages it cannot show, and a level
  3 host passes the `signal` and `reply` inbox options through to its client, which must leave
  out kinds it does not know. (40 §12)
- A push cannot be taken back: a phone whose app is closed may ring after another device
  answered, until it opens. (40 §8)
- A device clock more than 60 seconds off shows every call as missed. (196)
- The host profile names optional variables for a relay: STUN URLs, TURN URLs with a shared
  secret, or a Cloudflare key (hosts/README.md). A host may take others. The Cloudflare path
  has no vector: its credentials come from its API.
- Signals have no forward secrecy: a stolen device key reads old SDPs and addresses. The callee
  learns the caller's addresses unless a relay is forced; the relay sees both addresses and the
  volume. (40 §13)
- The binding of media to person holds only when the client hands the signed SDP to the browser
  unchanged; nothing outside the client can check that. (40 §4)
- Level 4 runs on the Python host only (step 14a). The Workers and Go hosts skip the suite's
  `test_calls.py` until steps 14b and 14c. The suite tests the policy's `signal`, a sealed
  offer, answer and hangup between two hosts with the offer's push (`kind`, `TTL: 60`), the
  inbox cases of call-refused.json, a reply with no policy entry, signal order and the 60-second
  timeout by the dev clock (220), and `ice-servers` empty and with a shared secret. It does not
  reach: the Cloudflare path (a fake in the host's own tests only, never the real API); decline,
  busy and glare, which are the client's (40 §7); the event stream's `kind` (the host's own tests
  only); the data channel (41), which no host sees. The SDPs are written by hand in the shape
  Chrome gives, not taken from a browser.
- A host that comes to hold the peer's key set turns its inbox from plain to sealed, but its side
  does not change and nothing tells the peer. A peer that read that inbox a moment before keeps it
  plain until its next fetch of the side (up to `max-age`, an hour) or an owner's `refresh`, and
  until then cannot send. Step 14a met this between the Python and Workers hosts, in 2 of 6
  runs of a test that watched for it; the suite's call tests `refresh` both sides once keyed. A fix would post `changed`
  when a connection becomes keyed, in every host at once (58). (30 §3, 175)
- The client's calls are tested between two browser contexts on one machine, with fake media and
  no relay (233). Calls across networks, a lost network mid-call, glare in a browser, and an
  offer arriving while another call rings are not drawn in a browser test; glare and `decide()`
  are vectors in `vectors.html`. A second offer while another rings is missed and the caller hears
  nothing until its 60 seconds run out (226).
- Without trickle ICE the caller waits up to 3 seconds for candidates before the offer goes; on a
  network with many interfaces a candidate gathered later is lost.
- A note's `from` is checked for its form only; nothing ties it to a reply the host saw (240).
  A note moved from the old local store has the host's `at`, not the time it was first kept, and
  an old address comes back as one line of `street-address` (246).
- A file over the channel is held whole in memory on both sides before it is shown, up to
  `MAX_CHANNEL_FILE`.
- Export carries no messages, policies, requests or push subscriptions. (172) It does carry
  notes (245).
