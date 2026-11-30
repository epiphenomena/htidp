# 00 Principles: how every resource is represented

These rules hold for every resource in this specification: the peer surface (invites and sides,
[10-connect.md](10-connect.md)) and the owner interface ([12-owner.md](12-owner.md)). The other
documents say only what is particular to their resources.

The words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY are used as in RFC 2119.

## 1. Transport

1. Every URL is an `https` URL. A host MUST NOT serve the protocol over plain `http`.
2. Development exception. A host started in **development mode** (a setting that is off by
   default) MAY serve, and MAY fetch, `http://localhost` and `http://127.0.0.1` URLs, with any
   port. Nothing else changes in development mode.
3. Bodies are UTF-8. JSON is `application/json`. HTML is `text/html; charset=utf-8`.
4. This specification fixes no URL layout. The paths in the examples are illustrations. A
   client or peer MUST NOT build a URL from parts; it uses the URLs it was given and the `href`
   values it finds.

## 2. Two forms at one URL

Every resource has an HTML form and a JSON form at the same URL. An invite and a side also have
a vCard form (SHOULD; see [11-card.md](11-card.md)).

The host chooses the form of a response from the request's `Accept` header:

1. Look only at the media types `application/json`, `text/vcard` and `text/html` named exactly in
   `Accept`. Ignore wildcards (`*/*`, `text/*`) and every other type. Ignore a type whose `q` is 0.
   Ignore `text/vcard` on a resource that has no vCard form.
2. If none is left, the form is HTML.
3. Otherwise the form is the one with the highest `q` (a missing `q` is 1). On a tie the order
   is JSON, then vCard, then HTML.

So `Accept: application/json` gets JSON, a browser gets HTML, and a request with no `Accept`
header or `Accept: */*` gets HTML. A host never answers `406`.

The same rule chooses the form of the response to a POST and the form of an error. The
`Content-Type` of a request body plays no part in it.

Every response whose form was chosen this way MUST carry `Vary: Accept`.

Resources answer `GET` and `HEAD`. Action URLs answer `POST`. Any other method gets `405` with
an `Allow` header.

## 3. The JSON form

A resource is a JSON object with these members:

| member    | value                                                                          |
|-----------|--------------------------------------------------------------------------------|
| `type`    | string. What kind of resource this is. Required.                               |
| `links`   | object, link name to `{"href": URL}`. Required; holds at least `self`.         |
| `actions` | object, action name to `{"href": URL, "fields": {...}}`. Required; may be `{}`. |
| others    | the data members of that type.                                                 |

- Every `href` in JSON is an absolute URL.
- `links.self.href` is the URL of the resource itself.
- An object nested in a list (an entry in the owner's card, a connection in the list of
  connections) is a resource too when it has a `type`: it has its own `links` and `actions`.
  Either a GET of its `self` gives the same object, or it is a **summary** of the object there:
  its `type` ends in `-summary`, and its `actions` is `{}` ([12-owner.md](12-owner.md),
  section 2).
- A member that has no value is left out. It is never `null`.

An action is something the holder of the resource may do. Every action is a POST to its `href`.
Within one resource, every action has a different `href`. `fields` is an object, field name to
field declaration, and is `{}` when the action takes no fields:

| member     | value                                                                         |
|------------|-------------------------------------------------------------------------------|
| `type`     | `text`, `url`, `json`, `boolean`, `integer` or `list`. Required.              |
| `required` | boolean. `true`: the request MUST carry the field, not empty. Default `false`. |
| `max`      | integer. The limit, by type (below). Optional.                                |
| `options`  | list of `{"value": string, "label": string}`. The values allowed. Optional; on `text` and `list` only. |

| field type | value                                   | `max` limits                              |
|------------|-----------------------------------------|-------------------------------------------|
| `text`     | a string                                | length in Unicode code points             |
| `url`      | an absolute URL                         | length in Unicode code points             |
| `json`     | any JSON value; each action says which  | length in bytes of the UTF-8 JSON text    |
| `boolean`  | true or false                           | not used                                  |
| `integer`  | a whole number, base 10                 | the largest value allowed                 |
| `list`     | a list of strings, in order             | not used                                  |

A field type a client does not know is treated as `text`.

**Lists.** A `list` field is never `required`; the empty list is a value like any other. Each
item is a string that is not empty. A host removes empty items and keeps only the first of any
item that repeats, then checks what is left.

**Options.** A field with `options` takes only the values listed, and a host answers `422` to
any other: for `text`, the value; for `list`, every item. A `text` field that is not required
may also be empty or left out, as section 5, rule 8 says. The options are the values allowed when the
resource was served; the host checks against the values it would list at the moment the
request arrives. `options` is in the order a person should see. Values are unique within one
field. `label` is text for a person, 1 to 200 code points, chosen by the host; a client MAY show
its own words instead. A field with `options` has no `max`. A `list` field SHOULD carry
`options`: without them a page has no way to offer the field (section 4, rule 9).

**Current value.** Where an action changes a resource, and that resource has a member with the
same name as a field with `options`, the member's value is the field's current value. A page
shows it ticked or selected (section 4, rule 9). Otherwise the field has no current value.

Schema: [schemas/links.json](schemas/links.json), [schemas/actions.json](schemas/actions.json).

## 4. The HTML form

The HTML form carries the same type, members, links and actions as the JSON form. A program can
read one out of the other by these rules. A person can use the page as it is.

1. **Root.** The resource of a page is the first element, in document order, that has a
   `data-type` attribute. Its value is the `type`. Hosts SHOULD put it on `<body>`.
2. **Nested resources.** An element inside the root that has both `data-member` and `data-type`
   is a nested resource (an item of a list). The rules below apply inside it in the same way.
3. **Scalar members.** A string, integer or boolean member is an element with
   `data-member="<name>"`. Its value is:
   - the `datetime` attribute, when the element is `<time datetime>`;
   - the `value` attribute, when the element is `<data value>`;
   - otherwise its text content, with leading and trailing white space removed and inner runs of
     white space made one space.

   Integers are written in base 10. Booleans are written `true` and `false`. This lets a page
   show "6 December 2026" to a person and `2026-12-06T18:30:00Z` to a program. The page does not
   mark which members are integers or booleans; a reader knows that from the member's name and
   the type it is on (rule 5).
4. **Object members.** A member whose value is an object is an element with `data-member` that
   contains the `data-member` elements of its own members. An element with `data-member` that
   has `data-member` elements in its scope (rule 6) is an object; one with none is a scalar.
5. **List members.** A member whose value is a list is written as one `data-member` element per
   item, all with the same name, in order. Each item is read by rules 2, 3, 4 and 7. A list of
   one item is one element. An empty list has no elements, so the page cannot tell it from a
   member left out. A reader takes a list member that its type always carries to be the empty
   list when no element names it, and any other list member to be absent. [names.md](names.md)
   says which members are lists, which of them are always carried, and which members are
   integers and booleans.
6. **Scope.** A `data-member` element belongs to the nearest ancestor that has `data-type` or
   `data-member`.
7. **Cards.** A member whose value is a card is an element with `data-member="<name>"` and the
   class `h-card`. Its value is what a microformats2 parser makes of that element
   ([11-card.md](11-card.md)).
8. **Links.** A link is `<a rel="<name>" href="...">` or `<link rel="<name>" href="...">`. `rel`
   may hold several names separated by spaces. A link belongs to the nearest ancestor that has
   `data-type`; a `<link>` in `<head>` belongs to the root. `href` may be relative; it is resolved
   against the URL of the page.
9. **Actions.** An action is `<form method="post" action="..." data-action="<name>">`. It belongs
   to the nearest ancestor that has `data-type`. Its fields are its controls (`input`, `textarea`,
   `select`) that have a `name`, except `type="hidden"`, `type="submit"` and `<button>`. Controls
   of one form that share a `name` make one field:

   | control                                                        | field type          |
   |----------------------------------------------------------------|---------------------|
   | `<input type="checkbox">` controls whose name is in `_lists` (rule 10) | `list`, with `options` |
   | any control with `data-field-type="json"`                      | `json`              |
   | `<input type="url">`                                           | `url`               |
   | `<input type="number">`                                        | `integer`           |
   | `<input type="checkbox" value="true">`                         | `boolean`           |
   | `<select>` without `multiple`                                  | `text`, with `options` |
   | `<input type="radio">` controls                                | `text`, with `options` |
   | anything else                                                  | `text`              |

   The `required` attribute is `required: true`; on radios, on any radio of the group.
   `maxlength` is `max` for `text`, `url` and `json`; the `max` attribute is `max` for `integer`.

   **Options.** The options of a field are read in document order:
   - From a `<select>`: each `<option>`. Its value is its `value` attribute, or its text when it
     has none. Its label is its text. An `<option>` whose value is empty is not an option; it
     stands for "no value" and is only allowed on a field that is not required.
   - From checkboxes or radios: each control. Its value is its `value` attribute, which it MUST
     have. Its label is the text of the `<label>` element that contains it, or else of the
     `<label>` whose `for` names the control's `id`. Every such control MUST have a label.

   Texts are read as in rule 3: trimmed, inner runs of white space made one space.

   **Current value.** A field with a current value (section 3) shows it: the checkboxes of the
   items in the list have `checked`, the radio of the value has `checked`, the `<option>` of the
   value has `selected`, and no other control or option has either. A field without one ticks
   nothing; a `<select>` then shows its first option, as a browser does, and a host that wants
   the owner to choose puts an empty `<option>` first (only where the field is not required).
   A `list` field without `options` cannot be shown in a page; the form leaves it out.
10. **Hidden inputs.** A form MAY hold `<input type="hidden">` controls that are not fields (a
    request-forgery token, for one). A program that submits the form MUST send them back as
    found. One name is set apart: a form that holds a `list` field MUST also hold
    `<input type="hidden" name="_lists" value="<field name>">`, one for each `list` field. No
    field is ever named `_lists`; names defined here never start with `_` (section 8).
11. **No script, nothing from elsewhere.** A page MUST work with scripting off. It MUST NOT load
    scripts, styles, fonts or images from a third party. Styles are inline or from the same host.
    The one exception is a `photo` in a card, which is wherever its owner put it.

What "the same" means, for a host and for a test:

- The `type` and every data member are equal in both forms.
- Every link in the JSON form is in the HTML form with the same URL. The HTML form MAY hold other
  `rel` values that HTML itself uses (`stylesheet`, `icon`, `noreferrer`); they are not links of
  the resource.
- Every action in the JSON form is a form in the HTML, and the other way round, with the same URL.
  The form holds every `required` field, declared the same way. It MAY leave out fields that are
  not required (`keys`, or a `json` field that only a program would fill). A field it holds is
  declared the same way, with the same `options` (values and labels) in the same order.
- Nested resources are compared by the same rules, each with its own links and actions.

Examples with real markup: [examples/invite.html](examples/invite.html),
[examples/connection.active.html](examples/connection.active.html),
[examples/connection.labelled.html](examples/connection.labelled.html), and for the owner
interface [examples/owner-card.html](examples/owner-card.html),
[examples/owner-view.html](examples/owner-view.html),
[examples/owner-connection.html](examples/owner-connection.html) and, for a list of summaries,
[examples/owner-connections.html](examples/owner-connections.html).

## 5. Action requests

1. An action is a `POST` to the action's `href`.
2. A host MUST accept the body as `application/x-www-form-urlencoded` and as `application/json`,
   told apart by the request's `Content-Type`. It MAY accept `multipart/form-data`. Any other
   `Content-Type` on a body that is not empty gets `415`.
3. A JSON body is one object, field name to value. `text` and `url` are strings, `integer` a
   number, `boolean` `true` or `false`, `list` an array of strings, and `json` the value itself,
   not a string holding it. A `json` field whose value is a string that is empty or only white
   space counts as left out, in a JSON body as in a form, since no `json` field here takes a
   blank string. (`keys` takes a string at level 2, a JWS, which is never blank: 20, section
   8.2.) A `list` is never written as one string. A JSON body needs no
   `_lists`; a `_lists` member in one is ignored. A `list` field left out of a JSON body is left
   as it was (rule 8).
4. A form body carries each field as a string: `integer` in base 10; `boolean` as `true` or
   `false`; `json` as JSON text. A `boolean` field left out of a form is `false`, which is what a
   browser sends for an unticked checkbox.
5. A `list` field in a form body is its name repeated, once for each item, in order:
   `entries=e1&entries=e3`. A browser sends only the ticked boxes, so "none ticked" and "not on
   the form" look the same. The `_lists` values (section 4, rule 10) tell them apart:
   - a list field named in `_lists` and present: the items present;
   - named in `_lists` and absent: the empty list;
   - not named in `_lists` and present: the items present;
   - neither: left out, as rule 8 says.

   A field that is not a `list` and appears more than once in a form body gets `422`. These
   rules hold for `multipart/form-data` too.
6. An action with no fields takes an empty body. The host MUST accept it with any `Content-Type`
   or none, and MUST also accept `{}`.
7. Before checking, a host removes leading and trailing white space from `text` and `url` values
   and from each item of a `list`.
8. **Empty and absent.** A field that is not `required` and arrives as an empty string means "no
   value". Where the action creates something, that is the same as leaving the field out. Where
   the action changes something, an empty string clears the value and a field left out leaves it
   as it was. A `list` is never an empty string; it is empty or it has items. A `list` left out
   of an action that creates something is the empty list unless the action says otherwise.
9. A field the host does not know is ignored.
10. A request body is at most 64 KiB (65,536 bytes) unless the action says otherwise. A larger one
   gets `413`.

## 6. Action responses

Each action in this specification names its **result**: the resource the action made or changed.

| the request asked for | the action made a new resource       | it changed one       | nothing to show |
|-----------------------|--------------------------------------|----------------------|-----------------|
| JSON                  | `201`, `Location`, body: the result  | `200`, body: result  | `204`, no body  |
| HTML                  | `303`, `Location`: the result        | `303`, same          | `303`, see below |

Where a JSON request gets `204`, the action says where an HTML request is sent. `303` is used so
that a browser follows with a GET and a reload does not post again.

A `Location` header holds an absolute URL.

## 7. Errors

An error has the same status code in every form.

- JSON: `Content-Type: application/problem+json`, an RFC 9457 object with at least `title` and
  `status`. `type` is `about:blank` or left out; this specification defines no problem types, and
  a client goes by the status code. `detail` is a sentence a person can read.
- HTML: a page whose root has `data-type="problem"` and members `status`, `title` and, when there
  is one, `detail`.
- With `422`, the object SHOULD hold `errors`: a list of `{"field": name, "detail": text}`.
- With `502`, the object SHOULD hold `peer-status`: the status code the other host answered, when
  it answered at all.
- In HTML, `errors` and `peer-status` are members of the page like the others, by the rules of
  section 4: `errors` is a list of objects, each with the members `field` and `detail`. A list
  of the same errors as plain text does not count.

Schema: [schemas/problem.json](schemas/problem.json). Examples:
[examples/problem.json](examples/problem.json), [examples/problem.gone.json](examples/problem.gone.json),
[examples/problem.peer.json](examples/problem.peer.json).

The status codes, and the one meaning each has here:

| code  | meaning                                                                                |
|-------|----------------------------------------------------------------------------------------|
| `200` | Here is the resource.                                                                  |
| `201` | The action made a resource; `Location` is its URL and the body is the resource.        |
| `202` | Level 3: a message was taken and stored for the owner (30, section 5).                 |
| `204` | Done; nothing to show.                                                                 |
| `303` | Done; an HTML client goes to `Location`.                                               |
| `304` | Not changed since the `ETag` in `If-None-Match`.                                       |
| `308` | This side has moved to `Location` ([10-connect.md](10-connect.md)).                    |
| `400` | The body cannot be read: bad JSON, bad form encoding, or JSON that is not an object.   |
| `401` | Owner interface: not signed in. At level 2, on the peer surface: a request that must be signed is not ([20-keys.md](20-keys.md), section 9.3). |
| `404` | No such resource. Also what a wrong secret gets.                                       |
| `405` | Wrong method. `Allow` lists the right ones.                                            |
| `409` | The action does not fit the state of the resource. Each action says when.              |
| `410` | The resource existed and is over: an ended side, a spent, expired or revoked invite.   |
| `413` | The body is too large.                                                                 |
| `415` | The body is neither form-encoded nor JSON.                                             |
| `422` | The body was read, but a required field is missing or a value breaks a rule.           |
| `429` | Too many requests. `Retry-After` gives seconds to wait.                                |
| `502` | The host had to reach another host to do this, and that failed.                        |

A host checks in this order and reports the first that fails: `401` (owner interface; for the
peer surface, 20 gives its own place), `404`,
`410`, `405`, `429`, `413`, `415`, `400`, `422`, `409`. Where an action needs a different order,
it says so.

## 8. Must-ignore, and names

1. A member, link, action or field that a reader does not know is ignored. It is never an error.
2. A resource whose `type` a reader does not know is ignored: where it was fetched, the fetch
   counts as failed; where it is an item in a list, the item is skipped.
3. A value outside the set this specification gives for a member (an unknown `state`) is treated
   as the most cautious known one. Each such member says which that is.
4. Names defined by this specification are plain tokens: lower-case letters, digits and hyphens.
   [names.md](names.md) lists them all. A name anyone else adds, of a member, link, action, field
   or `type`, MUST be a full `https` URL that they control, so that two additions never collide.
   In a card, the microformats2 rule holds instead: other properties are prefixed `x-`.

## 9. No versions

There are no version numbers in URLs, bodies or headers. A capability exists where its link or
action is shown, and only there. A host that does not offer something leaves its link or action
out. A reader that sees no link or action MUST NOT try the capability by guessing a URL.

It follows that which actions a resource shows may change with its state. Each resource says
when each of its actions is shown.

## 10. Secret URLs

Invites and sides are reached by secret URLs. Holding the URL is the permission.

1. The secret is in the path, never in the query or fragment. It holds at least 128 bits from a
   cryptographically secure random source: at least 22 characters of unpadded base64url, or 32
   of hex.
2. URLs under a secret URL (its action URLs, its vCard URL) are secret URLs too.
3. Every response from a secret URL MUST carry `Cache-Control` with `private`, and
   `Referrer-Policy: no-referrer`. It SHOULD carry `X-Robots-Tag: noindex`.
4. A host MUST NOT write a secret URL to a log in full. It logs at most the first 6 characters of
   the secret.
5. A wrong secret gets `404`, the same as any unknown path.
6. Two URLs are the same when their strings are equal, character for character. Nothing is
   normalised. A host therefore always writes each of its URLs the same way.
7. A URL is at most 2,048 characters, with no fragment and no user name or password.

## 11. Fetching a URL someone else supplied

A host fetches invites and sides whose URLs came from other people. Each such request, and each
POST of an action to another host, follows these rules.

1. The URL MUST be `https` (or fit the development exception) and fit rule 10.7. Otherwise the
   host does not fetch.
2. The host resolves the name and MUST refuse to connect when the address is loopback, private
   (10/8, 172.16/12, 192.168/16, fc00::/7), link-local (169.254/16, fe80::/10), carrier-grade NAT
   (100.64/10), unspecified or multicast. The check is on the address the connection is made to,
   not on an earlier lookup. In development mode loopback is allowed. A host whose platform
   resolves and connects for it, out of its sight (a Cloudflare Worker), meets this rule by
   refusing loopback names and address literals in these ranges, and by running only where the
   platform itself does not reach these ranges; its README says so.
3. Timeouts: 5 seconds to connect, 10 seconds for the whole exchange.
4. A response body over 64 KiB (65,536 bytes) is refused, whatever `Content-Length` says.
5. At most 3 redirects are followed, and each target passes rules 1 and 2. A POST follows only
   `307` and `308`.
6. The request carries `Accept: application/json`, and no cookies or credentials. It SHOULD carry
   a `User-Agent` naming the software.
7. A response that breaks any of these counts as a failed fetch.

A host need not fetch a `photo`. One that does (to keep a copy) follows the same rules with a cap
of 1 MiB.

## 12. Caching and freshness

1. Every `200` response to a GET carries an `ETag`. The JSON, HTML and vCard forms of one
   resource have different `ETag` values.
2. A host MUST honour `If-None-Match` and answer `304` with no body when the tag matches.
3. On a side, `Cache-Control: max-age=N` tells the peer how many seconds it may wait before
   asking again. A peer SHOULD NOT ask sooner, except after a `changed`
   ([10-connect.md](10-connect.md)) or when its owner asks for a refresh.
4. With no `max-age`, a peer asks at most once in 24 hours.
5. A host SHOULD send `max-age=3600` on a side and SHOULD NOT send more than `86400`. A peer MAY
   treat a larger value as `86400`.
6. A peer SHOULD ask again once the time is up, with `If-None-Match`, so that it holds what the
   side shows now.
7. `private` and `max-age` go in the one `Cache-Control` header: `Cache-Control: private,
   max-age=3600`.

## 13. Common values

| value       | form                                                                               |
|-------------|------------------------------------------------------------------------------------|
| time        | RFC 3339, UTC, whole seconds, `Z`: `2026-12-06T18:30:00Z`                          |
| id          | 1 to 64 characters of `A-Z a-z 0-9 _ -`. Opaque. Never reused by its host.         |
| URL         | absolute, at most 2,048 characters                                                 |
| text length | counted in Unicode code points                                                     |
