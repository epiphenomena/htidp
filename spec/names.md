# Names

Every name this specification defines, one line each. A name not listed here is either private to
a host (and then it is an `https` URL, or `x-...` inside a card) or to be ignored (00, section 8).

The last column says where the name is defined: the document (00 to 32) and the section.

## `type` values

| value               | what it is                                               | where   |
|---------------------|----------------------------------------------------------|---------|
| `invite`            | An invite: a URL one person hands another.               | 10 §2   |
| `connection`        | One side of a connection, as the other person sees it.   | 10 §4   |
| `problem`           | The HTML form of an error (`data-type` only; in JSON an error is `application/problem+json`). | 00 §7 |
| `owner`             | The owner's entry resource.                              | 12 §3   |
| `owner-card`        | The owner's whole card, as entries.                      | 12 §4   |
| `owner-entry`       | One value of one property on the owner's card.           | 12 §4   |
| `owner-note`        | Something the owner keeps about a connection, shaped as an entry. | 12 §7 |
| `owner-views`       | The list of views.                                       | 12 §5   |
| `owner-view`        | A named set of entries.                                  | 12 §5   |
| `owner-view-summary` | A view as the views list holds it, without actions.     | 12 §5   |
| `owner-invites`     | The list of the owner's usable invites.                  | 12 §6   |
| `owner-invite`      | One invite, as its owner sees it.                        | 12 §6   |
| `owner-connections` | The list of the owner's connections.                     | 12 §7   |
| `owner-connection`  | One connection, as its owner sees it.                    | 12 §7   |
| `owner-connection-summary` | A connection as the connections list holds it: a list row and a `self` link, without actions. | 12 §7 |
| `export`            | A dump of an owner's card, views and connections.        | 12 §8   |
| `keys`              | A side's owner's key set, on the peer surface.           | 20 §8.1 |
| `owner-keys`        | The owner's key set and this account's host key.         | 12 §9   |
| `key-set`           | The payload of a key set JWS. Not a resource.            | 20 §7.1 |
| `org`               | An organisation file at `/.well-known/htidp-org`.        | 21 §3.2 |
| `vouch`             | The payload of a vouch JWS. Not a resource.              | 21 §4.1 |
| `vouches`           | A side owner's vouches, on the peer surface.             | 21 §5.1 |
| `owner-vouches`     | The list of the owner's vouches.                         | 12 §10  |
| `owner-vouch`       | One vouch the owner holds, with its chain and views.     | 12 §10  |
| `owner-vouch-summary` | A vouch as the vouches list holds it, without actions. | 12 §10  |
| `document`          | The payload of a document signature. Not a resource.     | 22 §4.2 |
| `statement`         | The payload of a signed statement. Not a resource.       | 22 §5   |
| `signed-document`   | A bundle: a document's signature, key set and vouches.   | 22 §7.1 |
| `sealed`            | A sealed payload.                                        | 23 §4   |
| `inbox`             | A side's inbox: what this peer may send. Level 3.        | 30 §3   |
| `message`           | The payload of a signed message. Not a resource. Level 3. | 30 §4.2 |
| `owner-messages`    | A conversation: a page of up to 50 messages. Level 3.    | 12 §12  |
| `owner-message`     | One message, as its owner's host holds it. Level 3.      | 12 §12  |
| `owner-contact-form` | The owner's switch for the contact form. Level 3.       | 31 §2   |
| `contact-form`      | The public contact form. Level 3.                        | 31 §3   |
| `contact-sent`      | The page after a note is left. Level 3.                  | 31 §4   |
| `owner-requests`    | The list of notes left on the contact form. Level 3.     | 31 §5   |
| `owner-request-summary` | A request as the list holds it, without actions. Level 3. | 31 §5 |
| `owner-request`     | One note left on the contact form. Level 3.              | 31 §5   |
| `owner-pushes`      | The owner's push subscriptions. Level 3.                 | 32 §1   |
| `owner-push`        | One push subscription. Level 3.                          | 32 §1   |
| `notice`            | What a push or the event stream carries. Not a resource. Level 3. | 32 §2 |
| `owner-ice-servers` | The relay servers and credentials for calls. Level 4.    | 40 §9   |

Inside a card, `type` is a list, as microformats2 has it:

| value         | what it is                         | where  |
|---------------|------------------------------------|--------|
| `h-card`      | A card.                            | 11 §1  |
| `h-adr`       | A postal address.                  | 11 §4  |
| `h-x-labeled` | A value with a label.              | 11 §3  |

## `state` values

| value     | on                              | meaning                                             | where   |
|-----------|---------------------------------|-----------------------------------------------------|---------|
| `pending` | `connection`, `owner-connection` | The owner has not approved; no card is shown.      | 10 §4.3 |
| `active`  | `connection`, `owner-connection` | The card is shown.                                 | 10 §4.3 |
| `ended`   | `owner-connection` only         | Over. A side that has ended answers `410` instead.  | 12 §7   |

## Link names

| name          | on                                    | target                                              | where  |
|---------------|---------------------------------------|-----------------------------------------------------|--------|
| `self`        | every resource                        | The resource itself.                                | 00 §3  |
| `peer`        | `owner-connection`, `owner-connection-summary` | The other person's side of this connection. A side (`connection`) never has this link; it has the `peer` member. | 12 §7  |
| `vcard`       | `invite`, `connection`                | The card as vCard, whatever `Accept` says.          | 11 §7  |
| `owner`       | every owner resource but `owner`      | The owner resource.                                 | 12 §2  |
| `card`        | `owner`                               | The `owner-card`.                                   | 12 §3  |
| `views`       | `owner`                               | The `owner-views`.                                  | 12 §3  |
| `invites`     | `owner`                               | The `owner-invites`.                                | 12 §3  |
| `connections` | `owner`                               | The `owner-connections`.                            | 12 §3  |
| `side`        | `owner-connection`, `owner-connection-summary` | My side of the connection, as the peer sees it. | 12 §7  |
| `keys`        | `connection`                          | The side owner's `keys` resource. Level 2.          | 20 §8.1 |
| `keys`        | `owner`                               | The `owner-keys`. Level 2.                          | 12 §9  |
| `vouches`     | `connection`                          | The side owner's `vouches` resource, when its view shows one. Level 2. | 21 §5.1 |
| `vouches`     | `owner`                               | The `owner-vouches`. Level 2.                       | 12 §10 |
| `inbox`       | `connection`                          | The side's `inbox`, when this peer may send. Level 3. | 30 §3 |
| `connection`  | `inbox`                               | The side it belongs to. Level 3.                    | 30 §3  |
| `connection`  | `owner-messages`, `owner-message`     | The `owner-connection`. Level 3.                    | 12 §12 |
| `messages`    | `owner-connection`                    | The newest page of the conversation. Level 3.       | 12 §7  |
| `earlier`     | `owner-messages`                      | The 50 messages before this page. Level 3.          | 12 §12 |
| `later`       | `owner-messages`                      | The 50 messages after this page. Level 3.           | 12 §12 |
| `file`        | `owner-message`                       | The file box of a sealed file, as JSON. Level 3.    | 12 §12 |
| `requests`    | `owner`, `owner-contact-form`         | The `owner-requests`. Level 3.                      | 31 §5  |
| `requests`    | `owner-request`                       | The `owner-requests` it is in. Level 3.             | 31 §5  |
| `contact-form` | `owner`, `owner-requests`            | The `owner-contact-form`. Level 3.                  | 31 §2  |
| `form`        | `contact-sent`                        | The `contact-form`. Level 3.                        | 31 §4  |
| `pushes`      | `owner`                               | The `owner-pushes`. Level 3.                        | 32 §1  |
| `events`      | `owner`                               | The event stream, `text/event-stream`. Level 3.     | 32 §4  |
| `ice-servers` | `owner`                               | The `owner-ice-servers`. Level 4.                   | 40 §9  |

## Action names

| name         | on                  | does                                                         | where   |
|--------------|---------------------|--------------------------------------------------------------|---------|
| `connect`    | `invite`            | Offers a side; gets the inviter's side back.                 | 10 §3   |
| `leave-card` | `invite`            | A person with no host leaves their details.                  | 10 §8   |
| `changed`    | `connection`        | Tells this side's host that the peer's side has changed.     | 10 §5.1 |
| `end`        | `connection`        | The peer ends the connection.                                | 10 §6   |
| `moved`      | `connection`        | The peer's side has a new URL.                               | 10 §7   |
| `update`     | `owner`             | Sets the owner's name.                                       | 12 §3   |
| `export`     | `owner`             | Downloads a dump. Optional.                                  | 12 §8   |
| `import`     | `owner`             | Loads a dump into an empty owner. Optional.                  | 12 §8   |
| `add-entry`  | `owner-card`        | Adds an entry.                                               | 12 §4   |
| `update`     | `owner-entry`       | Changes an entry's value or label.                           | 12 §4   |
| `remove`     | `owner-entry`       | Deletes an entry.                                            | 12 §4   |
| `add-note`   | `owner-connection`  | Keeps a note on the connection.                              | 12 §7   |
| `update`     | `owner-note`        | Changes a note's value or label.                             | 12 §7   |
| `remove`     | `owner-note`        | Deletes a note.                                              | 12 §7   |
| `create`     | `owner-views`       | Makes a view.                                                | 12 §5   |
| `update`     | `owner-view`        | Renames a view or replaces its entries.                      | 12 §5   |
| `remove`     | `owner-view`        | Deletes a view nothing uses.                                 | 12 §5   |
| `create`     | `owner-invites`     | Makes an invite.                                             | 12 §6   |
| `revoke`     | `owner-invite`      | Kills an invite.                                             | 12 §6   |
| `accept`     | `owner-connections` | Takes an invite URL and runs the handshake.                  | 12 §7   |
| `approve`    | `owner-connection`  | Makes a pending side active.                                 | 12 §7   |
| `share`      | `owner-connection`  | Sets what this peer sees: view, `also`, `except`.            | 12 §7   |
| `rename`     | `owner-connection`  | Sets or clears the petname.                                  | 12 §7   |
| `refresh`    | `owner-connection`  | Fetches the peer's side now.                                 | 12 §7   |
| `end`        | `owner-connection`  | Ends the connection.                                         | 12 §7   |
| `remove`     | `owner-connection`  | Deletes an ended connection.                                 | 12 §7   |
| `forward`    | `owner-connection`  | Old host: redirect my old side to its new URL. Optional.     | 12 §8   |
| `verify`     | `owner-connection`  | Records how their root was checked; adopts an offered root. Level 2. | 12 §7 |
| `publish`    | `owner-keys`        | Sets the owner's key set. Level 2.                           | 12 §9   |
| `add`        | `owner-vouches`     | Adds a vouch chain. Level 2.                                 | 12 §10  |
| `update`     | `owner-vouch`       | Sets the views that show a vouch. Level 2.                   | 12 §10  |
| `remove`     | `owner-vouch`       | Deletes a vouch. Level 2.                                    | 12 §10  |
| `send`       | `inbox`             | The peer's host delivers a message. Level 3.                 | 30 §5   |
| `send`       | `owner-messages`    | The owner sends a message to the peer. Level 3.              | 12 §12  |
| `send`       | `contact-form`      | A stranger leaves a note. Level 3.                           | 31 §4   |
| `policy`     | `owner-view`        | Sets the view's message policy. Level 3.                     | 12 §5   |
| `policy`     | `owner-connection`  | Sets this connection's own policy, or goes back to the view's. Level 3. | 12 §7 |
| `digest`     | `owner`             | Sets the digest times and zone. Level 3.                     | 32 §3   |
| `update`     | `owner-contact-form` | Turns the form on or off, or renews its URL. Level 3.       | 31 §2   |
| `invite`     | `owner-request`     | Makes a one-use invite and removes the request. Level 3.     | 31 §5   |
| `delete`     | `owner-request`     | Deletes the request. Level 3.                                | 31 §5   |
| `add`        | `owner-pushes`      | Adds a push subscription. Level 3.                           | 32 §1   |
| `remove`     | `owner-push`        | Deletes a push subscription. Level 3.                        | 32 §1   |

## Members of every resource

| name      | value                                   | where |
|-----------|-----------------------------------------|-------|
| `type`    | string: what the resource is            | 00 §3 |
| `links`   | object: link name to `{href}`           | 00 §3 |
| `actions` | object: action name to `{href, fields}` | 00 §3 |
| `href`    | URL: of a link or an action             | 00 §3 |
| `fields`  | object: field name to field description | 00 §3 |

A field description:

| name       | value                                                          | where |
|------------|----------------------------------------------------------------|-------|
| `type`     | `text`, `url`, `json`, `boolean`, `integer` or `list`          | 00 §3 |
| `required` | boolean; default `false`; never `true` on a `list`             | 00 §3 |
| `max`      | integer: longest text, largest number, most bytes of JSON      | 00 §3 |
| `options`  | list of `{value, label}`: the values allowed, in order         | 00 §3 |
| `value`    | string: in an option, the value sent                           | 00 §3 |
| `label`    | string: in an option, the words a person sees                  | 00 §3 |

## Members of an error

| name          | value                                                   | where |
|---------------|---------------------------------------------------------|-------|
| `type`        | always `about:blank`, or left out                       | 00 §7 |
| `title`       | string: short and fixed for the status                  | 00 §7 |
| `status`      | integer: the HTTP status                                | 00 §7 |
| `detail`      | string: what went wrong this time                       | 00 §7 |
| `errors`      | list of `{field, detail}`, with `422`                   | 00 §7 |
| `field`       | string: the name of the field at fault                  | 00 §7 |
| `peer-status` | integer: the status the other host gave, with `502`     | 00 §7 |

## Members of `invite`

| name      | value                                              | where   |
|-----------|----------------------------------------------------|---------|
| `name`    | string: what the inviter calls themselves          | 10 §2.2 |
| `note`    | string: a line from the inviter                    | 10 §2.2 |
| `expires` | time: when the invite stops working                | 10 §2.2 |
| `card`    | card: what the inviter shows before connecting     | 10 §2.3 |

## Members of `connection`

| name    | value                                             | where   |
|---------|---------------------------------------------------|---------|
| `state` | `pending` or `active`                             | 10 §4.3 |
| `name`  | string: what this side's owner calls themselves   | 10 §4.2 |
| `card`  | card: shown only when `active`                    | 10 §4.2 |
| `peer`  | string: `sha256:` and the base64url SHA-256 of the peer URL | 10 §4.2 |

## Members of a card

| name         | value                                                         | where |
|--------------|---------------------------------------------------------------|-------|
| `type`       | list of strings: `["h-card"]`, `["h-adr"]`, `["h-x-labeled"]` | 11 §1 |
| `properties` | object: property name to list of values                       | 11 §1 |
| `value`      | string: the plain text of a nested item; on a `photo`, its URL | 11 §3 |
| `alt`        | string: the alt text of a `photo`                             | 11 §5 |

Card properties, each a list:

| name             | on            | where |
|------------------|---------------|-------|
| `name`           | `h-card`      | 11 §2 |
| `nickname`       | `h-card`      | 11 §2 |
| `photo`          | `h-card`      | 11 §2 |
| `tel`            | `h-card`      | 11 §2 |
| `email`          | `h-card`      | 11 §2 |
| `url`            | `h-card`      | 11 §2 |
| `adr`            | `h-card`      | 11 §2 |
| `org`            | `h-card`      | 11 §2 |
| `job-title`      | `h-card`      | 11 §2 |
| `bday`           | `h-card`      | 11 §2 |
| `note`           | `h-card`      | 11 §2 |
| `impp`           | `h-card`      | 11 §2 |
| `label`          | `h-x-labeled` | 11 §3 |
| `value`          | `h-x-labeled` | 11 §3 |
| `street-address` | `h-adr`       | 11 §4 |
| `locality`       | `h-adr`       | 11 §4 |
| `region`         | `h-adr`       | 11 §4 |
| `postal-code`    | `h-adr`       | 11 §4 |
| `country-name`   | `h-adr`       | 11 §4 |

## Members of the owner resources

| name          | on                                 | value                                                  | where |
|---------------|------------------------------------|--------------------------------------------------------|-------|
| `name`        | `owner`                            | string: the owner's name for themselves                | 12 §3 |
| `entries`     | `owner-card`                       | list of `owner-entry`                                  | 12 §4 |
| `id`          | every item                         | id: names the item for its life                        | 12 §2 |
| `property`    | `owner-entry`, `owner-note`        | string: a card property                                | 12 §4 |
| `value`       | `owner-entry`, `owner-note`        | string, or for `adr` an object of address parts        | 12 §4 |
| `label`       | `owner-entry`, `owner-note`        | string: the label                                      | 12 §4 |
| `views`       | `owner-views`                      | list of `owner-view-summary`                           | 12 §5 |
| `name`        | `owner-view`, `owner-view-summary` | string: the view's name                                | 12 §5 |
| `entries`     | `owner-view`, `owner-view-summary` | list of entry ids                                      | 12 §5 |
| `invites`     | `owner-invites`                    | list of `owner-invite`                                 | 12 §6 |
| `url`         | `owner-invite`                     | URL: the invite URL to hand over                       | 12 §6 |
| `name`        | `owner-invite`                     | string: the name the invite shows                      | 12 §6 |
| `note`        | `owner-invite`                     | string: the note the invite shows                      | 12 §6 |
| `view`        | `owner-invite`, `owner-connection` | id of a view                                           | 12 §6 |
| `review`      | `owner-invite`                     | boolean: the owner approves each connection            | 12 §6 |
| `uses-left`   | `owner-invite`                     | integer                                                | 12 §6 |
| `expires`     | `owner-invite`                     | time                                                   | 12 §6 |
| `created`     | `owner-invite`, `owner-connection` | time                                                   | 12 §6 |
| `connections` | `owner-connections`                | list of `owner-connection-summary`                     | 12 §7 |
| `state`       | `owner-connection`, `owner-connection-summary` | `pending`, `active` or `ended`: the state of my side | 12 §7 |
| `name`        | `owner-connection`                 | string: what I call myself on my side                  | 12 §7 |
| `theirs`      | `owner-connection`, `owner-connection-summary` | object: what I know of them                | 12 §7 |
| `petname`     | `owner-connection`, `owner-connection-summary` | string: my private name for them           | 12 §7 |
| `also`        | `owner-connection`                 | list of entry ids shared beyond the view               | 12 §7 |
| `except`      | `owner-connection`                 | list of entry ids withheld from the view               | 12 §7 |
| `one-sided`   | `owner-connection`, `owner-connection-summary` | boolean: a visitor who left a card         | 12 §7 |
| `was`         | `owner-connection`, `owner-connection-summary` | list of URLs my side had before a move     | 12 §8 |
| `notes`       | `owner-connection`                 | list of `owner-note`, in the order added               | 12 §7 |
| `from`        | `owner-note`                       | id of the reply the value came in                      | 12 §7 |
| `at`          | `owner-note`                       | time: when the host stored it                          | 12 §7 |
| `verified`    | `owner-connection`, `owner-connection-summary` | `no`, `safety-number` or `in-person`. Level 2. | 12 §7 |
| `safety-number` | `owner-connection`               | string: 12 groups of 5 digits. Level 2.                | 20 §10.2 |
| `jws`         | `owner-keys`                       | string: the owner's key set. Level 2.                  | 12 §9 |
| `seq`         | `owner-keys`                       | integer: its `seq`. Level 2.                           | 12 §9 |
| `root-kid`    | `owner-keys`                       | kid of its root. Level 2.                              | 12 §9 |
| `host-key`    | `owner-keys`                       | key: this account's host key. Level 2.                 | 12 §9 |
| `host-kid`    | `owner-keys`                       | kid of `host-key`. Level 2.                            | 12 §9 |
| `vouches`     | `owner-vouches`                    | list of `owner-vouch-summary`. Level 2.                | 12 §10 |
| `org`         | `owner-vouch`, `owner-vouch-summary` | string: the chain's domain. Level 2.                 | 12 §10 |
| `role`        | `owner-vouch`, `owner-vouch-summary` | string: the last link's role. Level 2.               | 12 §10 |
| `until`       | `owner-vouch`, `owner-vouch-summary` | time: the earliest `until` of the links. Level 2.    | 12 §10 |
| `chain`       | `owner-vouch`                      | list of vouch JWSs. Level 2.                           | 12 §10 |
| `views`       | `owner-vouch`                      | list of view ids that show it. Level 2.                | 12 §10 |
| `may-send`    | `owner-view`, `owner-connection`   | boolean: this contact may send messages. Level 3.      | 30 §2.1 |
| `kinds`       | `owner-view`, `owner-connection`   | list of kinds they may send. Level 3.                  | 30 §2.1 |
| `urgency`     | `owner-view`, `owner-connection`   | the highest urgency they may use. Level 3.             | 30 §2.1 |
| `policy`      | `owner-connection`                 | `view` or `own`: whose policy applies. Level 3.        | 12 §7 |
| `digest-times` | `owner`                           | list of `HH:00`. Level 3.                              | 32 §3 |
| `zone`        | `owner`                            | string: an IANA time zone. Level 3.                    | 32 §3 |
| `messages`    | `owner-messages`                   | list of `owner-message`, oldest first. Level 3.        | 12 §12 |
| `id`          | `owner-message`                    | string: the message's id. Level 3.                     | 30 §4.1 |
| `seq`         | `owner-message`                    | integer: its place in the conversation. Level 3.       | 12 §12 |
| `direction`   | `owner-message`                    | `in` or `out`. Level 3.                                | 12 §12 |
| `kind`        | `owner-message`                    | `text`, `file`, `request`, `retract`, or a later one. Level 3. | 30 §4.2 |
| `urgency`     | `owner-message`                    | `interrupt`, `digest` or `hold`. Level 3.              | 30 §2.1 |
| `at`          | `owner-message`                    | time: when this host stored it. Level 3.               | 12 §12 |
| `delivery`    | `owner-message`                    | `sent`, `delivered` or `failed`. Level 3.              | 30 §8 |
| `reason`      | `owner-message`                    | string: the peer's status, or `timeout`. Level 3.      | 30 §8 |
| `sealed`      | `owner-message`                    | object: the sealed payload. Level 3.                   | 12 §12 |
| `text`, `fields`, `retracts` | `owner-message`     | as posted, on a plain message. Level 3.                | 30 §4.5 |
| `on`          | `owner-contact-form`               | boolean: the form takes notes. Level 3.                | 31 §2 |
| `url`         | `owner-contact-form`               | URL: the form's public URL. Level 3.                   | 31 §2 |
| `name`, `tel`, `email`, `message` | `owner-request` | as the stranger gave them. Level 3.                   | 31 §5 |
| `received`    | `owner-request`, `owner-request-summary` | time. Level 3.                                   | 31 §5 |
| `requests`    | `owner-requests`                   | list of `owner-request-summary`. Level 3.              | 31 §5 |
| `vapid`       | `owner-pushes`                     | string: the host's VAPID public key. Level 3.          | 32 §1 |
| `pushes`      | `owner-pushes`                     | list of `owner-push`. Level 3.                         | 32 §1 |
| `name`, `endpoint`, `added` | `owner-push`         | the subscription. Level 3.                             | 32 §1 |
| `ice-servers` | `owner-ice-servers`                | list of `{urls, username, credential}`. Level 4.       | 40 §9 |
| `urls`        | an item of `ice-servers`           | list of `stun:`, `turn:` or `turns:` URLs. Level 4.    | 40 §9 |
| `username`, `credential` | an item of `ice-servers` | strings: the relay credential. Level 4.              | 40 §9 |
| `expires`     | `owner-ice-servers`                | time: when the credentials stop working. Level 4.      | 40 §9 |

Members of `keys` (peer surface): `jws`, string, the key set (20 §8.1).

Members of `theirs`:

| name      | value                                          | where |
|-----------|------------------------------------------------|-------|
| `state`   | `pending`, `active` or `ended`                 | 12 §7 |
| `name`    | string: their name                             | 12 §7 |
| `note`    | string: the note that came with them           | 12 §7 |
| `card`    | card: theirs, as last fetched or as left       | 12 §7 |
| `fetched` | time: when their side last answered            | 12 §7 |
| `summary` | string: one line about them, made by the host; in a summary only | 12 §7 |
| `photo`   | URL: their card's first `https` photo; in a summary only | 12 §7 |
| `keys`    | object: their key set as held. Level 2.        | 12 §7 |
| `vouches` | list of vouch JWSs: their side's `vouches`, as last fetched; not checked. Level 2. | 12 §7 |

Members of `theirs.keys`: `jws`, `seq` (integer), `root-kid`, `conflict` and `offered` (each a
key set JWS) (12 §7).

Members of a key set payload (20 §7.1): `type`, `root`, `seq`, `issued`, `devices`, `hosts`,
`revoked`. Of a device: `kid`, `name`, `sign`, `seal`, `added`. Of a host key: `kid`, `key`,
`may`, `until`. Values of `may`: `peer-requests`, `card`. Values of `verified`: `no`,
`safety-number`, `in-person`.

Members of a key set JWS header (20 §7.2): `alg` (`EdDSA`), `kid`. A vouch, document or
statement JWS has the same header.

Members of `vouches` (peer surface): `vouches`, a flat list of vouch JWSs (21 §5.1).

Members of an organisation file (21 §3.2): `type`, `domain`, `keys`, `revoked`.

Members of a vouch payload (21 §4.1): `type`, `id`, `org`, `issuer`, `subject`, `subject-key`,
`role`, `may-vouch`, `issued`, `until`. Reasons a chain is refused (21 §4.3): `chain`,
`too-long`, `form`, `header`, `payload`, `kid`, `org`, `signature`, `may-vouch`, `time`,
`revoked`, `subject`.

Members of a signed payload (22 §3 to §5): `type`, `signer`, `signed`, `to`; of a document,
also `name`, `media-type`, `size`, `sha256`, `statement`; of a statement, also `text`, `about`.
Reasons it is refused (22 §6): `too-long`, `form`, `header`, `payload`, `device`, `signature`,
`document`, `to`. Of a bundle (22 §7): `type`, `signature`, `keys`, `vouches`; outcomes
`verified`, `root-only`; reasons beyond 22 §6, `form`, `root`.

Members of a sealed payload (23 §4): `type`, `head`, `to`, `iv`, `ct`; of a wrap, `kid`, `enc`,
`key`. The head `X25519-HKDF-SHA256-AES-128-GCM`; the HPKE `info` `htidp sealed`. Reasons it is
refused (23 §6): `form`, `head`, `not-for-me`, `open`, `content`, then those of 22 §6.

Members of a message payload (30 §4.2): those of 22 §3 with `type` `message`, and `id`, `kind`,
`text`, `file`, `fields`, `retracts`; of `file`, `name`, `media-type`, `size`, `sha256`, `key`.
Kinds: `text`, `file`, `request`, `retract`; at level 4 also `signal` (40 §3) and `reply` (41
§5). Of a file box (30 §4.3): `iv`, `ct`; its associated data `htidp file`. Reasons a client
refuses a message after the seal opens (30 §6): `id`, `kind`, `file`, `device`, `to`; at level
4 also `signal` (40 §10) and `reply` (41 §5). Urgencies (30 §2.1): `interrupt`, `digest`,
`hold`. Delivery (30 §8): `sent`, `delivered`, `failed`; `reason` a status in decimal or
`timeout`.

Members of a signal (40 §3), beyond a message's: `call`, `step`, `sdp`, `media`, `seconds`.
Steps: `offer`, `answer`, `hangup`, `decline`, `busy`. Media: `audio`, `video`, `data`. What a
client does with an offer (40 §8): ring, or show it as missed. Members of a reply (41 §5):
`replies`, `properties`, and `text`.

The data channel (41 §2): label `htidp`; a text frame is a compact JWS, a binary frame a file
chunk. Reasons a frame is refused (41 §3, §4): `form`, `file`, `reply`, and those of 22 §6.

Members of a notice (32 §2): `type`, `urgency`, `at`, `connection`, `seq`, `count`, `requests`;
at level 4 also `kind`. The event stream's event name is `notice` (32 §4).

HTTP names used at level 3 (32 §2.1): `TTL`, `Urgency`, `Content-Encoding: aes128gcm`, and
`Authorization: vapid`.

HTTP names used at level 2 (20 §9): the signature label `htidp`; the headers `Signature-Input`,
`Signature`, `Content-Digest`, `Accept-Signature`; the invite fragment `k` (20 §10.1).

Members of `export` beyond those above:

| name       | on                  | value                           | where |
|------------|---------------------|---------------------------------|-------|
| `exported` | `export`            | time                            | 12 §8 |
| `keys`     | `export`            | string: the owner's key set. Level 2. | 12 §8 |
| `vouches`  | `export`            | list of `{id, chain, views}`. Level 2. | 12 §8 |
| `side`     | an exported connection | URL of my side               | 12 §8 |
| `peer`     | an exported connection | URL of their side            | 12 §8 |

## Action fields

| field            | on action                                 | type    | where   |
|------------------|-------------------------------------------|---------|---------|
| `side`           | `connect`, `moved`, `forward`             | url     | 10 §3   |
| `name`           | `connect`, `leave-card`, `accept`; `update` on `owner`; `create` on views and invites; `update` on a view | text | 10 §3 |
| `note`           | `connect`, `leave-card`, `accept`, `create` on invites | text | 10 §3 |
| `keys`           | `connect`                                 | json    | 10 §3   |
| `tel`            | `leave-card`                              | text    | 10 §8   |
| `email`          | `leave-card`                              | text    | 10 §8   |
| `card`           | `leave-card`                              | json    | 10 §8   |
| `property`       | `add-entry`, `add-note`                   | text    | 12 §4   |
| `value`          | `add-entry`, `add-note`, `update` on an entry or note | text | 12 §4 |
| `label`          | `add-entry`, `add-note`, `update` on an entry or note | text | 12 §4 |
| `street-address` | `add-entry`, `add-note`, `update` on an entry or note | text | 12 §4 |
| `locality`       | `add-entry`, `add-note`, `update` on an entry or note | text | 12 §4 |
| `region`         | `add-entry`, `add-note`, `update` on an entry or note | text | 12 §4 |
| `postal-code`    | `add-entry`, `add-note`, `update` on an entry or note | text | 12 §4 |
| `country-name`   | `add-entry`, `add-note`, `update` on an entry or note | text | 12 §4 |
| `from`           | `add-note`                                | text    | 12 §7   |
| `entries`        | `create` on views, `update` on a view     | list, with options | 12 §5 |
| `view`           | `create` on invites, `accept`, `share`    | text, with options | 12 §6 |
| `uses`           | `create` on invites                       | integer | 12 §6   |
| `expires`        | `create` on invites                       | integer | 12 §6   |
| `review`         | `create` on invites                       | boolean | 12 §6   |
| `invite`         | `accept`                                  | url     | 12 §7   |
| `also`           | `share`                                   | list, with options | 12 §7 |
| `except`         | `share`                                   | list, with options | 12 §7 |
| `petname`        | `rename`                                  | text    | 12 §7   |
| `data`           | `import`                                  | json    | 12 §8   |
| `verified`       | `verify`                                  | text, with options | 12 §7 |
| `root-kid`       | `verify`                                  | text, with options | 12 §7 |
| `jws`            | `publish`                                 | text    | 12 §9   |
| `new-root`       | `publish`                                 | boolean | 12 §9   |
| `chain`          | `add` on vouches                          | json    | 12 §10  |
| `views`          | `add` on vouches, `update` on a vouch     | list, with options | 12 §10 |
| `id`             | `send` on an inbox or a conversation      | text    | 30 §3   |
| `kind`           | `send` on an inbox or a conversation      | text, with options | 30 §3 |
| `urgency`        | `send` on an inbox or a conversation; `policy` | text, with options | 30 §3 |
| `sealed`         | `send` on an inbox or a conversation      | json    | 30 §3   |
| `file`           | `send` on an inbox or a conversation      | json    | 30 §3   |
| `text`           | `send` on an inbox or a conversation      | text    | 30 §3   |
| `fields`         | `send` on an inbox or a conversation      | list, with options | 30 §3 |
| `retracts`       | `send` on an inbox or a conversation      | text    | 30 §3   |
| `may-send`       | `policy`                                  | boolean | 12 §5, §7 |
| `kinds`          | `policy`                                  | list, with options | 12 §5, §7 |
| `use-view`       | `policy` on a connection                  | boolean | 12 §7   |
| `digest-times`   | `digest`                                  | list, with options | 32 §3 |
| `zone`           | `digest`                                  | text    | 32 §3   |
| `on`             | `update` on the contact form              | boolean | 31 §2   |
| `renew`          | `update` on the contact form              | boolean | 31 §2   |
| `name`, `tel`, `email`, `message` | `send` on the contact form | text | 31 §3   |
| `view`           | `invite` on a request                     | text, with options | 31 §5 |
| `endpoint`       | `add` on pushes                           | url     | 32 §1   |
| `p256dh`         | `add` on pushes                           | text    | 32 §1   |
| `auth`           | `add` on pushes                           | text    | 32 §1   |
| `name`           | `add` on pushes                           | text    | 32 §1   |

## HTML attributes and classes

| name               | meaning                                                      | where |
|--------------------|--------------------------------------------------------------|-------|
| `data-type`        | The `type` of the resource the element holds.                | 00 §4 |
| `data-member`      | The element holds the member of that name.                   | 00 §4 |
| `data-action`      | On a `<form>`: the action of that name.                      | 00 §4 |
| `data-field-type`  | On a control: `json`, where the control alone cannot say so. | 00 §4 |
| `rel`              | On `<a>` or `<link>`: the link of that name.                 | 00 §4 |
| `_lists`           | The name of a hidden input; its value names a `list` field of the form. Not a field. | 00 §4, §5 |
| `h-card`, `h-adr`, `h-x-labeled`, `p-*`, `u-*`, `dt-*` | microformats2 classes of a card. | 11 §5 |

## Member types a page does not show

A page writes every scalar member as text (00 §4). A reader knows the rest from these lists.

| kind                        | members                                                                      |
|-----------------------------|------------------------------------------------------------------------------|
| integer                     | `uses-left` (`owner-invite`); `status`, `peer-status` (error); `seq` (`owner-keys`, `theirs.keys`, `owner-message`) |
| boolean                     | `review` (`owner-invite`); `one-sided` (`owner-connection`, `owner-connection-summary`); `may-send` (`owner-view`, `owner-connection`); `on` (`owner-contact-form`) |
| list, always carried        | `entries` (`owner-card`, `owner-view`, `owner-view-summary`); `views` (`owner-views`); `invites` (`owner-invites`); `connections` (`owner-connections`); `also`, `except` (`owner-connection`); `entries`, `views`, `connections`, `vouches` (`export`); `vouches` (`vouches`, `owner-vouches`); `chain`, `views` (`owner-vouch`); `messages` (`owner-messages`); `requests` (`owner-requests`); `pushes` (`owner-pushes`); `sealed.to` (`owner-message`); `ice-servers` and `ice-servers.urls` (`owner-ice-servers`) |
| list, may be absent         | `was` (`owner-connection`, `owner-connection-summary`); `notes` (`owner-connection`); `errors` (error); `theirs.vouches` (`owner-connection`); `digest-times` (`owner`); `kinds` (`owner-view`, `owner-connection`); `fields` (`owner-message`) |

An always-carried list with no elements in a page is the empty list; a list that may be absent
is absent (00 §4, rule 5). Inside a card, the microformats2 parsing rules apply instead.
