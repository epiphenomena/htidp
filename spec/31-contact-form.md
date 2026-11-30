# 31 The contact form: notes from people not yet connected

This document is level 3, second of three. An inbox (30) takes messages only from contacts. The
contact form is the one door for everyone else: a public page where a stranger leaves a short note
and a way to reach them. The note lands in the owner's **requests**, apart from every
conversation, and the owner answers by sending an invite, or deletes it.

The form is opt-in. An account has none until its owner turns it on.

## 1. What the form gives, and what it does not

It gives a stranger a way to say "I'm Carol, we met at the bike swap, here is my email", with
nothing on their side but a browser. The page works with no script.

It does not give:

- **Secrecy.** A stranger has no key set the owner's host holds, so nothing is sealed. The host
  reads every note.
- **Identity.** The name, number and address are the stranger's word. The host checks their
  form and nothing else, and the owner's client shows them as said, not as known.
- **A reply channel.** The host never writes to the number or address. The owner does that, with
  an invite, by whatever means they like.
- **Interruption.** A note is always `hold`: it is never pushed (32), and the owner sees it when
  they next look.

## 2. The owner's switch

The owner resource (12, section 3) of a level 3 host shows a link `contact-form` to:

| member | type    | required      | meaning                                                   |
|--------|---------|---------------|-----------------------------------------------------------|
| `type` | string  | yes           | `owner-contact-form`                                      |
| `on`   | boolean | yes           | Whether the form takes notes.                             |
| `url`  | URL     | while `on`    | The form's public URL, to print or put on a web page.     |

Links: `self`, `owner`, `requests`.

### `update`

| field   | type    | required | meaning                                                         |
|---------|---------|----------|-----------------------------------------------------------------|
| `on`    | boolean | no       | Turn the form on or off.                                        |
| `renew` | boolean | no       | `true`: give the form a new URL. The old one answers `410` from then on. |

A field left out is left as it was. In a form body a `boolean` left out is `false` (00, section
5, rule 4), so the HTML page sends both, with `on` ticked as it stands.

The URL holds a secret of at least 128 bits (00, section 10), made when the form is first turned
on. Turning the form off and on again keeps it. While the form is off its URL answers `404`. A
URL put on a web page will be found by people the owner did not mean, and `renew` is how they
are shut out without closing the door to everyone.

Result: the form, `200`. To an HTML request, `303` to the form.

Schema: [schemas/owner-contact-form.json](schemas/owner-contact-form.json),
[schemas/owner-contact-form_update.json](schemas/owner-contact-form_update.json). Examples:
[owner-contact-form.json](examples/owner-contact-form.json) and its HTML twin
[owner-contact-form.html](examples/owner-contact-form.html),
[owner-contact-form_update.json](examples/owner-contact-form_update.json).

## 3. The form

A GET of the form's URL gives:

| member | type   | meaning                                                         |
|--------|--------|-----------------------------------------------------------------|
| `type` | string | `contact-form`                                                  |
| `name` | string | The owner's `name` (12, section 3).                             |

Links: `self`. It shows no card: the form is for reaching the owner, not for reading them. An
owner who wants strangers to see a card gives out an invite (10, section 2).

Action `send`:

| field     | type | required | max   | meaning                                              |
|-----------|------|----------|-------|------------------------------------------------------|
| `name`    | text | yes      | 80    | Who they are.                                        |
| `tel`     | text | no       | 32    | A phone number.                                      |
| `email`   | text | no       | 254   | An email address. It must hold an `@`.               |
| `message` | text | yes      | 2,000 | The note.                                            |

At least one of `tel` and `email` is required: a note with no way to answer it is not a request
to connect.

Schema: [schemas/contact-form.json](schemas/contact-form.json). Examples:
[contact-form.json](examples/contact-form.json) and its HTML twin
[contact-form.html](examples/contact-form.html).

## 4. Sending

The host checks a `send` in the order of 00, section 7. It answers `422` when `name` or
`message` is missing or too long, when both `tel` and `email` are missing, or when `email` has no
`@`; and `429`, with `Retry-After`, past the limits of section 6. Otherwise it stores the note in
the owner's requests and answers `204`; to an HTML request, `303` to the form's URL with `/sent`
added.

The `sent` page:

| member | type   | meaning                                                         |
|--------|--------|-----------------------------------------------------------------|
| `type` | string | `contact-sent`                                                  |
| `name` | string | The owner's `name`.                                             |

Links: `self`, and `form`, the form. The page says the note was left. It says nothing of whether
the owner will read it or answer, and it is the same for every sender, so it gives away nothing
about the owner.

The host does not tell the owner's devices by push. It sends a notice on the event stream (32,
section 2) so that an open app can show the requests count.

Schema: [schemas/contact-form_send.json](schemas/contact-form_send.json),
[schemas/contact-sent.json](schemas/contact-sent.json). Examples:
[contact-form_send.json](examples/contact-form_send.json),
[contact-sent.json](examples/contact-sent.json) and its HTML twin
[contact-sent.html](examples/contact-sent.html).

## 5. Requests

The owner resource of a level 3 host shows a link `requests` to the list of notes, newest first.
It holds summaries (12, section 2):

| member     | type   | meaning                                    |
|------------|--------|--------------------------------------------|
| `type`     | string | `owner-request-summary`                    |
| `id`       | id     |                                            |
| `name`     | string | The name they gave.                        |
| `received` | time   | When the note came.                        |

Its one link is `self`, the request. The list has the links `self`, `owner` and `contact-form`,
and no actions.

A request, at its `self`:

| member     | type   | required | meaning                                    |
|------------|--------|----------|--------------------------------------------|
| `type`     | string | yes      | `owner-request`                            |
| `id`       | id     | yes      |                                            |
| `name`     | string | yes      | As given. 1 to 80 characters.              |
| `tel`      | string | one of the two | As given.                            |
| `email`    | string | one of the two | As given.                            |
| `message`  | string | yes      | As given. 1 to 2,000 code points.          |
| `received` | time   | yes      |                                            |

Links: `self`, `requests`.

### `invite` (on a request)

| field  | type | required | meaning                                       |
|--------|------|----------|-----------------------------------------------|
| `view` | text | yes      | A view id, with options (12, section 2).     |

Makes an invite as `create` on invites does (12, section 6), with that view, one use, the default
expiry and no review, and removes the request. The owner's client then offers the invite's URL
to send to the number or address the request gives: by text message, by email, by whatever the
owner's device can do. The host sends nothing.

Result: the new invite, `201`. To an HTML request, `303` to the invite's page. `422` for an
unknown view.

### `delete` (on a request)

No fields. The request is gone. Answer `204`; to an HTML request, `303` to the requests list.

The list holds at most 500 requests. Once it is full, `send` answers `429` until the owner deletes
some. Dropping the oldest instead would let a flood of notes wash out the ones that matter.

Schema: [schemas/owner-requests.json](schemas/owner-requests.json),
[schemas/owner-request.json](schemas/owner-request.json),
[schemas/owner-request_invite.json](schemas/owner-request_invite.json). Examples:
[owner-requests.json](examples/owner-requests.json) and its HTML twin
[owner-requests.html](examples/owner-requests.html),
[owner-request.json](examples/owner-request.json) and its HTML twin
[owner-request.html](examples/owner-request.html),
[owner-request_invite.json](examples/owner-request_invite.json).

## 6. Limits

A host MUST limit `send`, and answer `429` with `Retry-After` past the limit. It SHOULD take at
most 3 notes an hour from one client address, and at most 50 a day for one form. A body is at most
64 KiB (00, section 5, rule 10). The limits are the host's: a host that sees abuse MAY go lower.

## 7. What a level 1 or level 2 peer sees

Nothing. The form is a page on the owner's host for people with no host at all. The owner
resource gains the links `contact-form` and `requests`, which only the owner's own client reads.

## 8. Security

**The URL is public by design.** Once printed, anyone can post to it. The limits of section 6,
the cap of section 5, and `renew` are what stand between the owner and a flood.

**What strangers say is unchecked.** A note can claim any name. The owner's client SHOULD show a
request as what someone said ("says they are Carol Sample"), never as a contact.

**Text.** Every member of a request came from a stranger and MUST be escaped where it is shown.
A `tel` or `email` MUST NOT be made a link that does anything but start a call or a message.

**No tracking.** The host SHOULD NOT keep the client address of a note once the limits of section
6 no longer need it.
