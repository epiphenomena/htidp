# 11 The card

A card is what one person shows another: a name and ways to reach them. It appears as the `card`
member of an invite and of a side ([10-connect.md](10-connect.md)), and in the owner interface
([12-owner.md](12-owner.md)).

## 1. Model

A card is a microformats2 **h-card**.

- Its JSON form is the h-card as a microformats2 parser gives it: an item with `type` and
  `properties`.
- Its HTML form is h-card markup.
- Its vCard form is section 7.

```json
{
  "type": ["h-card"],
  "properties": {
    "name": ["Alice Example"],
    "tel": ["+15555550100"],
    "email": ["alice@a.example"]
  }
}
```

Rules for the JSON form:

1. `type` is a list that holds `h-card`.
2. `properties` is an object. Every property value is a list, even when it has one item. A
   property with no values is left out.
3. `name` MUST be present with at least one value.
4. The order of a list is the owner's order. The first value is the one to prefer.
5. An item of a list is a string, or a nested item (sections 3 and 4), or, for `photo` only, the
   object `{"value": URL, "alt": text}` that a parser makes of an image with alt text.

There is no field-level request in the protocol. The card a peer sees is whatever the owner's
view gives that peer, and it changes when the owner changes it.

Schema: [schemas/card.json](schemas/card.json). Examples: [examples/card.json](examples/card.json),
[examples/card.name-only.json](examples/card.name-only.json).

## 2. Properties

| property    | HTML class    | value                                                                   |
|-------------|---------------|-------------------------------------------------------------------------|
| `name`      | `p-name`      | The full name, as the owner writes it.                                  |
| `nickname`  | `p-nickname`  | A short name.                                                           |
| `photo`     | `u-photo`     | An `https` URL of an image the peer can GET with no credentials.        |
| `tel`       | `p-tel`       | A phone number. E.164 (`+15555550100`) where possible.                  |
| `email`     | `p-email`     | A bare address, `alice@a.example`. No `mailto:`.                        |
| `url`       | `u-url`       | An `http` or `https` URL: a home page, a profile.                       |
| `adr`       | `p-adr`       | A postal address: a nested `h-adr` (section 4).                         |
| `org`       | `p-org`       | An organisation.                                                        |
| `job-title` | `p-job-title` | A job title.                                                            |
| `bday`      | `dt-bday`     | A birthday: `YYYY-MM-DD`, or `--MM-DD` with no year.                    |
| `note`      | `p-note`      | Free text.                                                              |
| `impp`      | `u-impp`      | A messaging address as a URI: `xmpp:alice@a.example`, `sip:...`.        |

Any other microformats2 property passes through. A host that stores a card keeps properties it
does not know. A client shows them as text or ignores them. Properties that are not in the
microformats2 h-card vocabulary are named `x-<something>`.

Limits. A string value is at most 1,024 characters. A card has at most 100 values in all. A host
SHOULD keep a card it serves under 16 KiB as JSON, and MUST keep the side that holds it under
64 KiB. A host that is given a larger card (`leave-card`) answers `422`.

`email` uses `p-email`, not `u-email`, and `tel` uses `p-tel`, so that the parsed value is the
bare address or number and not a `mailto:` or `tel:` URL.

## 3. Labelled values

A value may carry a label: this number is the mobile, that address is work. A labelled value is
a nested item of type `h-x-labeled`:

```json
{
  "type": ["h-x-labeled"],
  "properties": {
    "label": ["mobile"],
    "value": ["+15555550100"]
  },
  "value": "+15555550100"
}
```

- `properties.label` holds one string of at most 40 characters. Labels are free text. `mobile`,
  `home` and `work` are suggested, in lower case, so that clients can recognise them.
- `properties.value` holds exactly one item: the value itself, a string or (for `adr`) an `h-adr`.
- The outer `value` is the plain string of the value: the string itself, or the `value` of the
  `h-adr`.
- Any property may hold labelled values. A list may mix labelled and plain values.

A consumer MUST accept both forms wherever a value is expected. One that does not show labels
reads `properties.value[0]` and carries on.

The matching HTML:

```html
<p class="p-tel h-x-labeled">
  <span class="p-label">mobile</span>
  <span class="p-value value"><a href="tel:+15555550100">+15555550100</a></span>
</p>
```

The class `value` beside `p-value` is what makes a parser give the outer `value` as the number
alone and not "mobile +15555550100" (the microformats2 value class pattern). The link sits inside
the `p-value` element, not on it; a lone `<a>` directly under the item would be parsed as an
implied `url` property.

## 4. Addresses

An address is a nested `h-adr` item:

```json
{
  "type": ["h-adr"],
  "properties": {
    "street-address": ["1 Main Street"],
    "locality": ["Springfield"],
    "region": ["IL"],
    "postal-code": ["62701"],
    "country-name": ["USA"]
  },
  "value": "1 Main Street, Springfield, IL, 62701, USA"
}
```

- The parts are `street-address`, `locality`, `region`, `postal-code` and `country-name`. Each is
  optional and at most 200 characters. At least one MUST be present.
- `value` is the parts that are present, in that order, joined by a comma and a space.
- A consumer MUST also accept a plain string as an `adr` value and show it as one line.

```html
<p class="p-adr h-adr"><span class="p-street-address">1 Main Street</span>, <span
  class="p-locality">Springfield</span>, <span class="p-region">IL</span>, <span
  class="p-postal-code">62701</span>, <span class="p-country-name">USA</span></p>
```

A labelled address wraps the `h-adr` as section 3 says:
`<p class="p-adr h-x-labeled"><span class="p-label">home</span> <span class="p-value value h-adr">...</span></p>`.
The full markup is in [examples/connection.labelled.html](examples/connection.labelled.html), and
what it parses to in [examples/connection.labelled.json](examples/connection.labelled.json).

## 5. The HTML form

A card in a page is one element with class `h-card`. Where it is a member of a resource it also
has `data-member="card"` (00, section 4).

```html
<section class="h-card" data-member="card">
  <p class="p-name">Alice Example</p>
  <p><a class="p-tel" href="tel:+15555550100">+15555550100</a></p>
  <p><a class="p-email" href="mailto:alice@a.example">alice@a.example</a></p>
  <p><a class="u-url" href="https://alice.example/">alice.example</a></p>
  <p>Birthday <time class="dt-bday" datetime="1990-04-12">12 April 1990</time></p>
</section>
```

The HTML MUST parse, by the microformats2 parsing rules, to the same `type` and `properties` as
the JSON form of the same card. Three things in those rules need care:

1. **Implied properties.** A parser adds `name`, `photo` or `url` by itself in some cases: an
   item with no explicit properties, or a lone `<img>` or `<a>` directly under the item. Give
   `p-name` explicitly, and do not put a bare `<a>` or `<img>` as a direct child of the `h-card`
   or of a nested item. Wrap it, as above.
2. **Images.** `<img class="u-photo" src alt="...">` with an `alt` attribute parses to
   `{"value": URL, "alt": text}`. That form is allowed for `photo`, and a consumer MUST accept it
   beside a plain string. The JSON form of the card then holds the same object.
3. **White space.** A `p-` value is the text of its element with white space trimmed. Keep the
   text of a value on one line, or let the markup add no words of its own inside it.

When two forms of a card are compared, `type` and `properties` are compared. The `value` of a
nested item follows from its properties and a consumer SHOULD NOT depend on it.

## 6. From entries to a card

An owner's card is a list of entries, and a view picks some of them (12). The card a host serves
on a side or an invite is built like this:

1. Take the entry ids of the view. Add the connection's `also`. Remove its `except`. (An invite
   has only a view.)
2. Keep the entries in the order of the owner's card.
3. Each entry gives one value of its `property`. An entry with a `label` gives a labelled value.
   An `adr` entry gives an `h-adr`.
4. If the result has no `name`, add `name` with the `name` of the side or invite.

## 7. The vCard form

A host SHOULD offer a side that is `active`, and an invite, as vCard 4 (RFC 6350). It does so in
two ways, both or neither:

- `Accept: text/vcard` on the resource's own URL gets the vCard (00, section 2).
- The resource shows a link named `vcard`. Its URL always answers the vCard, whatever `Accept`
  says, so a page can link to it: `<a rel="vcard" href="..." type="text/vcard" download>`.

The response is `Content-Type: text/vcard; charset=utf-8`, with `Content-Disposition: attachment;
filename="<name>.vcf"` and the headers of any secret URL. A `pending` side has no vCard form and
no `vcard` link. A host that has a `vcard` URL for such a side answers it `404` while the side is
`pending`, and `410` once it has ended, as the side does.

| property    | vCard                                                                              |
|-------------|------------------------------------------------------------------------------------|
| `name`      | `FN`, the first value. Required. If there is none, the `name` of the side or invite. |
| `nickname`  | `NICKNAME`                                                                         |
| `photo`     | `PHOTO`, the URL                                                                   |
| `tel`       | `TEL;VALUE=uri:tel:+15555550100` when the number is E.164; otherwise `TEL:` and the text |
| `email`     | `EMAIL`                                                                            |
| `url`       | `URL`                                                                              |
| `adr`       | `ADR:;;street-address;locality;region;postal-code;country-name`. A plain string goes in the street component. |
| `org`       | `ORG`                                                                              |
| `job-title` | `TITLE`                                                                            |
| `bday`      | `BDAY`: `19900412`, or `--0412` with no year                                       |
| `note`      | `NOTE`                                                                             |
| `impp`      | `IMPP`                                                                             |
| any other   | left out                                                                           |

Labels become the `TYPE` parameter: `home` and `work` as they are; `mobile` as `cell` on `TEL`.
Any other label is left out. Each value of a property gives one line, in order. Text is escaped
as RFC 6350 section 3.4 says, lines end in CRLF and are folded at 75 bytes.

The vCard MUST NOT hold the URL of the side or invite. It is a secret, and a vCard gets copied
into address books.

```text
BEGIN:VCARD
VERSION:4.0
FN:Alice Example
PHOTO:https://a.example/p/Tn4bV7cXq2Mw9KjR5sLh8A.jpg
TEL;VALUE=uri;TYPE=cell:tel:+15555550100
EMAIL:alice@a.example
EMAIL;TYPE=work:alice@work.example
ADR;TYPE=home:;;1 Main Street;Springfield;IL;62701;USA
URL:https://alice.example/
BDAY:19900412
END:VCARD
```

That is the vCard of [examples/connection.labelled.json](examples/connection.labelled.json),
and is kept as [examples/connection.labelled.vcf](examples/connection.labelled.vcf). The vCard
of [examples/connection.active.json](examples/connection.active.json) is
[examples/connection.active.vcf](examples/connection.active.vcf).

## 8. Showing a card from someone else

A card comes from another person and MUST be treated as untrusted text.

1. Escape every value before putting it in a page.
2. Make a link only from a value whose scheme is known: `url` with `http` or `https`; `tel` and
   `email` as `tel:` and `mailto:` links built by the consumer; `impp` with `xmpp`, `sip` or
   `sips`. Show anything else as text. Never make a link from a `javascript:` or `data:` URL.
3. Load a `photo` only from an `https` URL. Loading it tells the photo's host the viewer's
   address and the time. A host MAY keep its own copy of a peer's photo and show that instead
   (00, section 11). An owner's own host SHOULD serve their photo from a secret URL.
