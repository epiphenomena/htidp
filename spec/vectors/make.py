# /// script
# requires-python = ">=3.11"
# dependencies = ["cryptography>=50"]
# ///
"""Write the test vectors of 20-keys.md, 21-vouch.md, 22-sign.md and 23-seal.md into
spec/vectors/.

Run:  uv run --script spec/vectors/make.py

Every value comes from fixed inputs (seeds made from fixed labels, fixed times), so a second run
writes the same files byte for byte. Ed25519 signatures are deterministic, so they are exact.
Sealing is not: a real sealer draws a fresh ephemeral key, content key and iv each time. Here
they come from fixed labels too, so that the files stay the same; the vectors say "open this",
not "sealing gives exactly this" (23 §8). spec/check.py reads these files and checks each value
its own way; it does not import this.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives import hashes, hpke, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

HERE = Path(__file__).resolve().parent
WORDS = (HERE / "bip39-english.txt").read_text(encoding="ascii").split("\n")[:2048]
assert len(WORDS) == 2048

PKCS8_PREFIX = bytes.fromhex("302e020100300506032b657004220420")
MAX_JWS = 16384 - 2  # the keys field is json, max 16,384 bytes; a JSON string adds two quotes
CAPS = {"devices": 16, "hosts": 4, "revoked": 32, "name": 40}


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def kid(public: bytes) -> str:
    return "sha256:" + b64u(hashlib.sha256(public).digest())


def seed(label: str) -> bytes:
    """A fixed 32-byte input, so that the vectors never change."""
    return hashlib.sha256(("htidp vector: " + label).encode()).digest()


def compact(value) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


# --- 20 §4: the phrase and the root ---------------------------------------------------------


def phrase_of(entropy: bytes) -> str:
    assert len(entropy) == 32
    check = hashlib.sha256(entropy).digest()[0]
    bits = int.from_bytes(entropy, "big") << 8 | check  # 264 bits
    return " ".join(WORDS[(bits >> (11 * (23 - i))) & 0x7FF] for i in range(24))


def root_seed(entropy: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"htidp root key", info=b"ed25519").derive(entropy)


def ed_public(private_seed: bytes) -> bytes:
    key = Ed25519PrivateKey.from_private_bytes(private_seed)
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def x_public(private: bytes) -> bytes:
    key = X25519PrivateKey.from_private_bytes(private)
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def pkcs8_of(private_seed: bytes) -> bytes:
    der = Ed25519PrivateKey.from_private_bytes(private_seed).private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    assert der == PKCS8_PREFIX + private_seed, "the fixed prefix of 20 §4 does not hold"
    return der


def sign(private_seed: bytes, message: bytes) -> bytes:
    return Ed25519PrivateKey.from_private_bytes(private_seed).sign(message)


# --- the people -------------------------------------------------------------------------------

ISSUED_1 = "2026-11-29T18:00:00Z"
ISSUED_2 = "2026-12-14T09:30:00Z"
UNTIL = "2027-11-29T18:00:00Z"


class Person:
    def __init__(self, name: str):
        self.entropy = seed(name + " entropy")
        self.phrase = phrase_of(self.entropy)
        self.seed = root_seed(self.entropy)
        self.root = ed_public(self.seed)
        self.kid = kid(self.root)


def device(label: str, name: str, added: str) -> dict:
    sign_seed, seal_private = seed(label + " sign"), seed(label + " seal")
    sign_pub, seal_pub = ed_public(sign_seed), x_public(seal_private)
    return {
        "inputs": {"sign-seed": sign_seed.hex(), "seal-private": seal_private.hex()},
        "entry": {"kid": kid(sign_pub), "name": name, "sign": b64u(sign_pub), "seal": b64u(seal_pub), "added": added},
    }


def host_key(label: str) -> dict:
    s = seed(label + " host key")
    pub = ed_public(s)
    return {"inputs": {"seed": s.hex()},
            "entry": {"kid": kid(pub), "key": b64u(pub), "may": ["peer-requests", "card"], "until": UNTIL}}


alice, bob = Person("alice"), Person("bob")
phone = device("alice phone", "Alice's phone", ISSUED_1)
laptop = device("alice laptop", "Alice's laptop", ISSUED_1)
new_phone = device("alice new phone", "Alice's new phone", ISSUED_2)
bob_phone = device("bob phone", "Bob's phone", ISSUED_1)
alice_host = host_key("a.example alice")
bob_host = host_key("b.example bob")


# --- 20 §7: the key set -----------------------------------------------------------------------


def key_set_payload(person: Person, seq: int, issued: str, devices, hosts, revoked) -> dict:
    return {
        "type": "key-set",
        "root": b64u(person.root),
        "seq": seq,
        "issued": issued,
        "devices": [d["entry"] for d in devices],
        "hosts": [h["entry"] for h in hosts],
        "revoked": revoked,
    }


def jws(header: dict | bytes, payload: dict | bytes, signer: bytes) -> dict:
    hb = header if isinstance(header, bytes) else compact(header)
    pb = payload if isinstance(payload, bytes) else compact(payload)
    signing_input = (b64u(hb) + "." + b64u(pb)).encode("ascii")
    sig = sign(signer, signing_input)
    return {"header": hb.decode("utf-8"), "payload": pb.decode("utf-8"), "signing-input": signing_input.decode(),
            "signature": b64u(sig), "jws": signing_input.decode() + "." + b64u(sig)}


def header_for(person: Person) -> dict:
    return {"alg": "EdDSA", "kid": person.kid}


alice_1_payload = key_set_payload(alice, 1, ISSUED_1, [phone, laptop], [alice_host], [])
alice_1 = jws(header_for(alice), alice_1_payload, alice.seed)
alice_2_payload = key_set_payload(alice, 2, ISSUED_2, [laptop, new_phone], [alice_host], [phone["entry"]["kid"]])
alice_2 = jws(header_for(alice), alice_2_payload, alice.seed)
bob_1_payload = key_set_payload(bob, 1, ISSUED_1, [bob_phone], [bob_host], [])
bob_1 = jws(header_for(bob), bob_1_payload, bob.seed)


def tamper_signature(token: str) -> str:
    head, body, sig = token.split(".")
    raw = bytearray(base64.urlsafe_b64decode(sig + "=="))
    raw[0] ^= 0x01
    return f"{head}.{body}.{b64u(bytes(raw))}"


def refused_key_sets() -> list[dict]:
    cases = []

    def case(name: str, reason: str, token: str, note: str) -> None:
        cases.append({"name": name, "reason": reason, "note": note, "jws": token})

    many = [device(f"alice spare {i}", f"Spare {i:02d} " + "x" * 30, ISSUED_1) for i in range(48)]
    big = jws(header_for(alice), key_set_payload(alice, 3, ISSUED_2, many, [alice_host], []), alice.seed)["jws"]
    assert len(big) > MAX_JWS
    case("too-long", "too-long", big, f"{len(big)} bytes, more than {MAX_JWS}.")

    case("padding", "form", alice_1["jws"].split(".")[0] + "=." + ".".join(alice_1["jws"].split(".")[1:]),
         "The header part ends in '=': base64url here has no padding.")

    dup = compact(alice_1_payload).replace(b'"seq":1,', b'"seq":1,"seq":2,', 1)
    case("duplicate-member", "form", jws(header_for(alice), dup, alice.seed)["jws"],
         "The payload names seq twice. Readers that keep the first or the last would disagree.")

    case("alg", "header", jws({"alg": "ES256", "kid": alice.kid}, alice_1_payload, alice.seed)["jws"],
         "alg is not EdDSA.")

    case("crit", "header", jws({"alg": "EdDSA", "kid": alice.kid, "crit": ["exp"], "exp": 1}, alice_1_payload, alice.seed)["jws"],
         "The header has crit.")

    over = key_set_payload(alice, 3, ISSUED_2, [device(f"alice extra {i}", f"Extra {i}", ISSUED_1) for i in range(17)], [alice_host], [])
    case("too-many-devices", "payload", jws(header_for(alice), over, alice.seed)["jws"],
         "17 devices; at most 16.")

    zero = dict(alice_1_payload, seq=0)
    case("seq-zero", "payload", jws(header_for(alice), zero, alice.seed)["jws"], "seq is 0; it starts at 1.")

    case("kid", "kid", jws({"alg": "EdDSA", "kid": bob.kid}, alice_1_payload, alice.seed)["jws"],
         "The header kid is Bob's root kid, the payload root is Alice's.")

    case("bad-signature", "signature", tamper_signature(alice_1["jws"]), "One bit of the signature flipped.")

    case("not-root", "signature", jws(header_for(alice), alice_1_payload, bytes.fromhex(phone["inputs"]["sign-seed"]))["jws"],
         "Signed by Alice's phone, not by her root.")

    wrong_kid = json.loads(json.dumps(alice_1_payload))
    wrong_kid["devices"][0]["kid"] = laptop["entry"]["kid"]
    case("device-kid", "keys", jws(header_for(alice), wrong_kid, alice.seed)["jws"],
         "The phone's kid is the laptop's: not the digest of its sign key, and a kid twice.")

    both = dict(alice_1_payload, revoked=[laptop["entry"]["kid"]])
    case("revoked-listed", "keys", jws(header_for(alice), both, alice.seed)["jws"],
         "The laptop is listed in devices and in revoked.")
    return cases


# --- 20 §8: what a peer does with a key set it is offered ----------------------------------------

other_2 = jws(header_for(alice), dict(alice_2_payload, devices=[laptop["entry"]]), alice.seed)
alice_3 = jws(header_for(alice), dict(alice_2_payload, seq=3, issued="2027-01-04T12:00:00Z"), alice.seed)
carol = Person("carol")
carol_9 = jws(header_for(carol), key_set_payload(carol, 9, ISSUED_2, [], [alice_host], []), carol.seed)

seq_cases = [
    {"name": "lower", "held": alice_2["jws"], "offered": alice_1["jws"], "outcome": "lower",
     "note": "seq 1 after seq 2: refused; the held set stays."},
    {"name": "same", "held": alice_2["jws"], "offered": alice_2["jws"], "outcome": "same",
     "note": "The same bytes again: nothing changes."},
    {"name": "conflict", "held": alice_2["jws"], "offered": other_2["jws"], "outcome": "conflict",
     "note": "seq 2 again with other bytes: the held set stays, and the owner is shown both."},
    {"name": "higher", "held": alice_2["jws"], "offered": alice_3["jws"], "outcome": "accept",
     "note": "seq 3, same root: it replaces the held set."},
    {"name": "new-root", "held": alice_2["jws"], "offered": carol_9["jws"], "outcome": "new-root",
     "note": "Another root: the held set stays; the new one is offered to the owner."},
]


# --- 20 §9: signed requests and responses ----------------------------------------------------------

CREATED = int(datetime(2026, 11, 29, 18, 0, tzinfo=timezone.utc).timestamp())


def content_digest(body: bytes) -> str:
    return "sha-256=:" + b64(hashlib.sha256(body).digest()) + ":"


def signed_request(name: str, method: str, uri: str, body: bytes, host: dict, created: int) -> dict:
    components = ['"@method"', '"@target-uri"']
    lines = [f'"@method": {method}', f'"@target-uri": {uri}']
    headers = {}
    if body:
        digest = content_digest(body)
        headers["Content-Type"] = "application/json"
        headers["Content-Digest"] = digest
        components.append('"content-digest"')
        lines.append(f'"content-digest": {digest}')
    params = "(" + " ".join(components) + f');created={created};keyid="{host["entry"]["kid"]}"'
    lines.append(f'"@signature-params": {params}')
    base = "\n".join(lines)
    sig = sign(bytes.fromhex(host["inputs"]["seed"]), base.encode("ascii"))
    headers["Signature-Input"] = "htidp=" + params
    headers["Signature"] = "htidp=:" + b64(sig) + ":"
    return {"name": name, "method": method, "target-uri": uri, "body": body.decode("utf-8"), "created": created,
            "keyid": host["entry"]["kid"], "key": host["entry"]["key"], "signature-base": base,
            "signature-b64url": b64u(sig), "headers": headers}


def signed_response(name: str, status: int, uri: str, body: bytes, host: dict, created: int) -> dict:
    digest = content_digest(body)
    params = f'("@status" "content-digest" "@target-uri";req);created={created};keyid="{host["entry"]["kid"]}"'
    base = "\n".join([f'"@status": {status}', f'"content-digest": {digest}', f'"@target-uri";req: {uri}',
                      f'"@signature-params": {params}'])
    sig = sign(bytes.fromhex(host["inputs"]["seed"]), base.encode("ascii"))
    return {"name": name, "status": status, "request-target-uri": uri, "body": body.decode("utf-8"),
            "created": created, "keyid": host["entry"]["kid"], "key": host["entry"]["key"],
            "signature-base": base, "signature-b64url": b64u(sig),
            "headers": {"Content-Type": "application/json", "Content-Digest": digest,
                        "Signature-Input": "htidp=" + params, "Signature": "htidp=:" + b64(sig) + ":"}}


ALICE_SIDE = "https://a.example/c/p7Qm2VxK9sJd4LwT8nRb6g"
BOB_SIDE = "https://b.example/c/Xh5cN1tGy8Wq3ZfB7mKa2Q"
requests = [
    signed_request("moved", "POST", ALICE_SIDE + "/moved", compact({"side": "https://b.example/c/Rt6yH2pLq9VxW4ZnC8mKe3"}),
                   bob_host, CREATED),
    signed_request("end", "POST", ALICE_SIDE + "/end", b"", bob_host, CREATED + 60),
    signed_request("get", "GET", ALICE_SIDE, b"", bob_host, CREATED + 120),
]
side_body = compact({
    "type": "connection", "state": "active", "name": "Alice",
    "card": {"type": ["h-card"], "properties": {"name": ["Alice Example"], "tel": ["+15555550100"]}},
    "peer": "sha256:" + b64u(hashlib.sha256(BOB_SIDE.encode()).digest()),
    "links": {"self": {"href": ALICE_SIDE}, "keys": {"href": ALICE_SIDE + "/keys"}},
    "actions": {"changed": {"href": ALICE_SIDE + "/changed", "fields": {}},
                "moved": {"href": ALICE_SIDE + "/moved", "fields": {"side": {"type": "url", "required": True, "max": 2048}}},
                "end": {"href": ALICE_SIDE + "/end", "fields": {}}},
})
responses = [signed_response("side", 200, ALICE_SIDE, side_body, alice_host, CREATED + 120)]


# --- 20 §10: the safety number -------------------------------------------------------------------


def safety_number(a: bytes, b: bytes) -> dict:
    low, high = sorted([a, b])
    digest = hashlib.sha256(low + high).digest()
    digits = f"{int.from_bytes(digest, 'big') % 10**60:060d}"
    return {"input": (low + high).hex(), "sha256": digest.hex(), "digits": digits,
            "shown": " ".join(digits[i:i + 5] for i in range(0, 60, 5))}


# --- 20 §7.4: how many devices fit -----------------------------------------------------------------


def budget() -> dict:
    t = "2026-11-29T18:00:00Z"
    full_key = b64u(bytes(32))
    full_kid = "sha256:" + b64u(bytes(32))

    def size(n_devices: int, n_hosts: int, n_revoked: int, name: str) -> int:
        payload = {"type": "key-set", "root": full_key, "seq": 2**53 - 1, "issued": t,
                   "devices": [{"kid": full_kid, "name": name, "sign": full_key, "seal": full_key, "added": t}] * n_devices,
                   "hosts": [{"kid": full_kid, "key": full_key, "may": ["peer-requests", "card"], "until": t}] * n_hosts,
                   "revoked": [full_kid] * n_revoked}
        return len(b64u(compact({"alg": "EdDSA", "kid": full_kid}))) + 1 + len(b64u(compact(payload))) + 1 + 86

    def most(n_hosts: int, n_revoked: int, name: str) -> int:
        n = 0
        while size(n + 1, n_hosts, n_revoked, name) <= MAX_JWS:
            n += 1
        return n

    ascii_name, wide_name = "A" * CAPS["name"], "\U0001F600" * CAPS["name"]
    return {
        "max-jws": MAX_JWS,
        "caps": CAPS,
        "how": "Compact JSON, no \\u escapes, every key and kid at full length, seq at 2^53-1, "
               "every device name at 40 code points.",
        "devices-that-fit": [
            {"hosts": 1, "revoked": 0, "name": "40 ASCII letters", "devices": most(1, 0, ascii_name)},
            {"hosts": 1, "revoked": 0, "name": "40 four-byte characters", "devices": most(1, 0, wide_name)},
            {"hosts": 4, "revoked": 32, "name": "40 ASCII letters", "devices": most(4, 32, ascii_name)},
            {"hosts": 4, "revoked": 32, "name": "40 four-byte characters", "devices": most(4, 32, wide_name)},
        ],
        "at-the-caps": {"name": "40 four-byte characters",
                        "bytes": size(CAPS["devices"], CAPS["hosts"], CAPS["revoked"], wide_name)},
    }


# --- 21: organisations and vouches ---------------------------------------------------------------

MAX_VOUCH = 2048
NOW = "2026-12-01T12:00:00Z"
V_UNTIL = "2027-03-01T00:00:00Z"
ACME = "acme.example"

acme = Person("acme")
acme_desk = device("acme desk", "Acme front desk", ISSUED_1)
acme_1 = jws(header_for(acme), key_set_payload(acme, 1, ISSUED_1, [acme_desk], [], []), acme.seed)
other = Person("other")
other_1 = jws(header_for(other), key_set_payload(other, 1, ISSUED_1, [], [], []), other.seed)
dana, erin = Person("dana"), Person("erin")


def vouch_id(label: str) -> str:
    return b64u(seed("vouch id " + label))[:22]


def vouch(label: str, issuer: Person, subject: Person, role: str, may_vouch: bool, until: str,
          org: str = ACME, issued: str = ISSUED_1, subject_key: bytes | None = None, signer: bytes | None = None) -> str:
    payload = {"type": "vouch", "id": vouch_id(label), "org": org, "issuer": issuer.kid, "subject": subject.kid,
               "subject-key": b64u(subject_key or subject.root), "role": role, "may-vouch": may_vouch,
               "issued": issued, "until": until}
    token = jws(header_for(issuer), payload, signer or issuer.seed)["jws"]
    assert len(token) <= MAX_VOUCH
    return token


def org_file(domain: str, key_set: dict, revoked: list[str]) -> dict:
    return {"type": "org", "domain": domain, "keys": key_set["jws"], "revoked": revoked}


v_bob = vouch("acme bob", acme, bob, "Support", False, V_UNTIL)
v_carol = vouch("acme carol", acme, carol, "Regional office", True, "2027-06-01T00:00:00Z")
v_dana = vouch("carol dana", carol, dana, "Support lead", True, "2027-03-31T00:00:00Z")
v_dana_bob = vouch("dana bob", dana, bob, "Support", False, "2027-04-15T00:00:00Z")
chain_1, chain_3 = [v_bob], [v_carol, v_dana, v_dana_bob]

org_files = {
    "acme": org_file(ACME, acme_1, [vouch_id("acme old")]),
    "acme-revoked": org_file(ACME, acme_1, [vouch_id("acme old"), vouch_id("carol dana")]),
    "other": org_file("other.example", other_1, []),
}


def shown(org: str, role: str, until: str) -> str:
    return f"{org} vouches: {role}, until {until[:10]}"


vouch_cases = [
    {"name": "chain-of-1", "org-file": "acme", "chain": chain_1, "now": NOW, "root": bob.kid,
     "outcome": {"org": ACME, "role": "Support", "until": V_UNTIL, "shown": shown(ACME, "Support", V_UNTIL)},
     "note": "Acme's root vouches for Bob."},
    {"name": "chain-of-3", "org-file": "acme", "chain": chain_3, "now": NOW, "root": bob.kid,
     "outcome": {"org": ACME, "role": "Support", "until": "2027-03-31T00:00:00Z",
                 "shown": shown(ACME, "Support", "2027-03-31T00:00:00Z")},
     "note": "Acme vouches for Carol, Carol for Dana, Dana for Bob. The role is the last link's; "
             "the chain counts until its earliest until, Dana's."},
]


def vouch_refused() -> list[dict]:
    cases = []

    def case(name: str, reason: str, chain: list[str], note: str, org: str = "acme", now: str = NOW,
             root: str = bob.kid) -> None:
        cases.append({"name": name, "reason": reason, "org-file": org, "chain": chain, "now": now, "root": root,
                      "note": note})

    big = jws(header_for(acme), {"type": "vouch", "id": vouch_id("big"), "org": ACME, "issuer": acme.kid,
                                 "subject": bob.kid, "subject-key": b64u(bob.root), "role": "Support",
                                 "may-vouch": False, "issued": ISSUED_1, "until": V_UNTIL, "x": "x" * 1200},
              acme.seed)["jws"]
    assert len(big) > MAX_VOUCH
    case("too-long", "too-long", [big], f"{len(big)} bytes, more than {MAX_VOUCH}. (The unknown member x "
         "would be ignored, but the size is checked first.)")
    year = vouch("year", acme, bob, "Support", False, "2027-12-01T18:00:00Z")
    case("more-than-a-year", "payload", [year], "until is 367 days after issued; at most 366.")
    case("subject-key", "kid", [vouch("subject key", acme, bob, "Support", False, V_UNTIL, subject_key=alice.root)],
         "subject-key is Alice's root key; subject is Bob's root kid.")
    v_erin = vouch("dana erin", dana, erin, "Support lead", True, "2027-03-31T00:00:00Z")
    v_erin_bob = vouch("erin bob", erin, bob, "Support", False, V_UNTIL)
    case("four-links", "chain", [v_carol, v_dana, v_erin, v_erin_bob], "Four links; at most three.")
    case("broken", "chain", [v_carol, v_dana_bob],
         "The second link's issuer is Dana; the first link's subject is Carol.")
    v_other = vouch("acme other", acme, bob, "Support", False, V_UNTIL, org="other.example")
    case("wrong-domain", "org", [v_other], "Acme's root signed a vouch for other.example. The file at "
         "other.example names another root.", org="other")
    case("bad-signature", "signature", [tamper_signature(v_bob)], "One bit of the signature flipped.")
    forged = vouch("forged", dana, bob, "Support", False, V_UNTIL, signer=bob.seed)
    case("forged-link", "signature", [v_carol, v_dana, forged],
         "The last link names Dana as issuer but is signed by Bob's root.")
    v_carol_plain = vouch("acme carol plain", acme, carol, "Regional office", False, "2027-06-01T00:00:00Z")
    case("no-may-vouch", "may-vouch", [v_carol_plain, vouch("carol bob", carol, bob, "Support", False, V_UNTIL)],
         "Acme vouched for Carol without may-vouch; Carol vouches for Bob anyway.")
    case("expired", "time", chain_1, "now is the until of the vouch: a vouch counts before its until.",
         now=V_UNTIL)
    case("not-yet", "time", chain_1, "now is 301 seconds before issued; the allowance is 300.",
         now="2026-11-29T17:54:59Z")
    case("revoked", "revoked", chain_3, "The org file lists the id of the middle link, Carol's vouch for Dana.",
         org="acme-revoked")
    case("wrong-subject", "subject", chain_1, "A good chain for Bob, shown on a connection whose root is Alice's.",
         root=alice.kid)
    return cases


def vouch_size() -> dict:
    t = "2026-11-29T18:00:00Z"
    full_kid = "sha256:" + b64u(bytes(32))
    payload = {"type": "vouch", "id": "x" * 64, "org": ("a" * 63 + ".") * 3 + "a" * 61, "issuer": full_kid,
               "subject": full_kid, "subject-key": b64u(bytes(32)), "role": "\U0001F600" * 80, "may-vouch": False,
               "issued": t, "until": t}
    assert len(payload["org"]) == 253
    n = len(b64u(compact({"alg": "EdDSA", "kid": full_kid}))) + 1 + len(b64u(compact(payload))) + 1 + 86
    assert n <= MAX_VOUCH
    return {"max-jws": MAX_VOUCH, "at-the-caps": n,
            "how": "Every member at its longest: id 64, org 253, role 80 four-byte characters, may-vouch false."}


# --- 22: signed documents and statements ------------------------------------------------------------

DOCUMENT = ("Service order 4471\n\nAcme Example will replace the router at 1 Main Street, Springfield,\n"
            "on 2026-12-08. Price: 120.00 USD.\n").encode("utf-8")
DOC_HASH = b64u(hashlib.sha256(DOCUMENT).digest())
SIGN_CAPS = {"name": 255, "media-type": 255, "statement": 1000, "text": 2000, "about": 2048, "to": 16}


def device_header(d: dict) -> dict:
    return {"alg": "EdDSA", "kid": d["entry"]["kid"]}


def device_seed(d: dict) -> bytes:
    return bytes.fromhex(d["inputs"]["sign-seed"])


doc_payload = {"type": "document", "signer": bob.kid, "name": "order-4471.txt", "media-type": "text/plain; charset=utf-8",
               "size": len(DOCUMENT), "sha256": DOC_HASH, "signed": "2026-12-01T12:05:00Z",
               "statement": "I confirm this order for Acme Example."}
doc_sig = jws(device_header(bob_phone), doc_payload, device_seed(bob_phone))
bundle = {"type": "signed-document", "signature": doc_sig["jws"], "keys": bob_1["jws"], "vouches": chain_1}
statement_payload = {"type": "statement", "signer": alice.kid, "text": "I approve service order 4471.",
                     "signed": "2026-12-15T10:00:00Z", "about": "sha256:" + DOC_HASH}
statement = jws(device_header(new_phone), statement_payload, device_seed(new_phone))


def sign_size() -> dict:
    t = "2026-11-29T18:00:00Z"
    full_kid = "sha256:" + b64u(bytes(32))
    wide = "\U0001F600"
    common = {"signer": full_kid, "signed": t, "to": [full_kid] * SIGN_CAPS["to"]}
    doc = {"type": "document", **common, "name": wide * SIGN_CAPS["name"], "media-type": "a" * SIGN_CAPS["media-type"],
           "size": 2**53 - 1, "sha256": b64u(bytes(32)), "statement": wide * SIGN_CAPS["statement"]}
    st = {"type": "statement", **common, "text": wide * SIGN_CAPS["text"], "about": "h" * SIGN_CAPS["about"]}

    def size(p):
        return len(b64u(compact({"alg": "EdDSA", "kid": full_kid}))) + 1 + len(b64u(compact(p))) + 1 + 86

    out = {"max-jws": MAX_JWS, "caps": SIGN_CAPS, "document-at-the-caps": size(doc), "statement-at-the-caps": size(st),
           "how": "Every member at its longest, text in four-byte characters, 16 roots in to."}
    assert out["document-at-the-caps"] <= MAX_JWS and out["statement-at-the-caps"] <= MAX_JWS
    return out


def sign_vectors() -> dict:
    return {
        "inputs": {"bob-phone": bob_phone["inputs"], "alice-new-phone": new_phone["inputs"]},
        "document": DOCUMENT.decode("utf-8"),
        "cases": [
            {"name": "document", "as": "document", "jws": doc_sig["jws"], "document": DOCUMENT.decode("utf-8"),
             "held": bob_1["jws"], **{k: doc_sig[k] for k in ("header", "payload", "signing-input", "signature")},
             "outcome": {"result": "verified", "signer": bob.kid, "device": "Bob's phone"},
             "note": "Bob's phone signs the order. The verifier holds Bob's key set."},
            {"name": "statement", "as": "statement", "jws": statement["jws"], "held": alice_2["jws"],
             **{k: statement[k] for k in ("header", "payload", "signing-input", "signature")},
             "outcome": {"result": "verified", "signer": alice.kid, "device": "Alice's new phone"},
             "note": "Alice's new phone approves the order; about is the order's hash."},
            {"name": "bundle", "as": "bundle", "bundle": bundle, "document": DOCUMENT.decode("utf-8"),
             "held": bob_1["jws"], "org-file": "acme", "now": NOW,
             "outcome": {"result": "verified", "signer": bob.kid, "device": "Bob's phone",
                         "vouches": [shown(ACME, "Support", V_UNTIL)]},
             "note": "The bundle as Alice receives it; she holds Bob's key set from their connection."},
            {"name": "bundle-root-only", "as": "bundle", "bundle": bundle, "document": DOCUMENT.decode("utf-8"),
             "held": None, "org-file": "acme", "now": NOW,
             "outcome": {"result": "root-only", "signer": bob.kid, "device": "Bob's phone",
                         "vouches": [shown(ACME, "Support", V_UNTIL)]},
             "note": "The same bundle at a verifier that holds no key set for Bob: it proves only this root."},
        ],
        "size": sign_size(),
    }


def sign_refused() -> list[dict]:
    changed = DOCUMENT.replace(b"120.00", b"12.00").decode("utf-8")
    old_phone = jws(device_header(phone), dict(statement_payload, signed="2026-11-30T10:00:00Z"), device_seed(phone))
    claims = jws(device_header(bob_phone), dict(statement_payload, signer=bob.kid), device_seed(bob_phone))
    return [
        {"name": "changed-document", "reason": "document", "as": "document", "jws": doc_sig["jws"], "document": changed,
         "held": bob_1["jws"], "note": "The price in the document changed from 120.00 to 12.00."},
        {"name": "revoked-device", "reason": "device", "as": "statement", "jws": old_phone["jws"], "held": alice_2["jws"],
         "note": "Signed by Alice's lost phone, which her key set 2 revokes."},
        {"name": "statement-as-document", "reason": "payload", "as": "document", "jws": statement["jws"],
         "document": DOCUMENT.decode("utf-8"), "held": alice_2["jws"],
         "note": "A statement offered where a document signature is expected."},
        {"name": "bad-signature", "reason": "signature", "as": "statement", "jws": tamper_signature(statement["jws"]),
         "held": alice_2["jws"], "note": "One bit of the signature flipped."},
        {"name": "other-signer", "reason": "device", "as": "statement", "jws": claims["jws"], "held": alice_2["jws"],
         "note": "Bob's phone signs as Bob, checked against Alice's key set: signer is not its root."},
        {"name": "bundle-other-root", "reason": "root", "as": "bundle", "bundle": bundle,
         "document": DOCUMENT.decode("utf-8"), "held": alice_2["jws"],
         "note": "The bundle is from Bob; the verifier expected it from Alice, whose key set it holds."},
    ]


# --- 23: sealed payloads ------------------------------------------------------------------------------

HEAD = "X25519-HKDF-SHA256-AES-128-GCM"
INFO = b"htidp sealed"
KEM_ID, KDF_ID, AEAD_ID = 0x0020, 0x0001, 0x0001


def i2osp(n: int, w: int) -> bytes:
    return n.to_bytes(w, "big")


def extract(salt: bytes, ikm: bytes) -> bytes:
    return hmac.new(salt, ikm, hashlib.sha256).digest()


def _expand(prk: bytes, info: bytes, length: int) -> bytes:
    """RFC 5869 Expand. (The library's HKDF does extract and expand together; HPKE needs them apart.)"""
    out, block, i = b"", b"", 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([i]), hashlib.sha256).digest()
        out, i = out + block, i + 1
    return out[:length]


def labeled_extract(suite: bytes, salt: bytes, label: bytes, ikm: bytes) -> bytes:
    return extract(salt, b"HPKE-v1" + suite + label + ikm)


def labeled_expand(suite: bytes, prk: bytes, label: bytes, info: bytes, length: int) -> bytes:
    return _expand(prk, i2osp(length, 2) + b"HPKE-v1" + suite + label + info, length)


KEM_SUITE = b"KEM" + i2osp(KEM_ID, 2)
HPKE_SUITE = b"HPKE" + i2osp(KEM_ID, 2) + i2osp(KDF_ID, 2) + i2osp(AEAD_ID, 2)


def hpke_seal(pk_r: bytes, sk_e: bytes, info: bytes, aad: bytes, pt: bytes) -> dict:
    """RFC 9180 base mode, single shot, by hand from X25519, HMAC-SHA256 and AES-128-GCM."""
    enc = x_public(sk_e)
    dh = X25519PrivateKey.from_private_bytes(sk_e).exchange(X25519PublicKey.from_public_bytes(pk_r))
    eae_prk = labeled_extract(KEM_SUITE, b"", b"eae_prk", dh)
    shared = labeled_expand(KEM_SUITE, eae_prk, b"shared_secret", enc + pk_r, 32)
    context = b"\x00" + labeled_extract(HPKE_SUITE, b"", b"psk_id_hash", b"") + \
        labeled_extract(HPKE_SUITE, b"", b"info_hash", info)
    secret = labeled_extract(HPKE_SUITE, shared, b"secret", b"")
    key = labeled_expand(HPKE_SUITE, secret, b"key", context, 16)
    nonce = labeled_expand(HPKE_SUITE, secret, b"base_nonce", context, 12)
    return {"enc": enc, "shared": shared, "context": context, "secret": secret, "key": key, "nonce": nonce,
            "ct": AESGCM(key).encrypt(nonce, pt, aad)}


def rfc9180_a1() -> dict:
    """RFC 9180 appendix A.1.1, the first encryption: our HPKE must give the RFC's bytes."""
    want = {
        "info": "4f6465206f6e2061204772656369616e2055726e",
        "skEm": "52c4a758a802cd8b936eceea314432798d5baf2d7e9235dc084ab1b9cfa2f736",
        "pkEm": "37fda3567bdbd628e88668c3c8d7e97d1d1253b6d4ea6d44c150f741f1bf4431",
        "skRm": "4612c550263fc8ad58375df3f557aac531d26850903e55a9f23f21d8534e8ac8",
        "pkRm": "3948cfe0ad1ddb695d780e59077195da6c56506b027329794ab02bca80815c4d",
        "shared_secret": "fe0e18c9f024ce43799ae393c7e8fe8fce9d218875e8227b0187c04e7d2ea1fc",
        "key_schedule_context": "00725611c9d98c07c03f60095cd32d400d8347d45ed67097bbad50fc56da742d07cb6cffde"
                                "367bb0565ba28bb02c90744a20f5ef37f30523526106f637abb05449",
        "secret": "12fff91991e93b48de37e7daddb52981084bd8aa64289c3788471d9a9712f397",
        "key": "4531685d41d65f03dc48f6b8302c05b0",
        "base_nonce": "56d890e5accaaf011cff4b7d",
        "pt": "4265617574792069732074727574682c20747275746820626561757479",
        "aad": "436f756e742d30",
        "ct": "f938558b5d72f1a23810b4be2ab4f84331acc02fc97babc53a52ae8218a355a96d8770ac83d07bea87e13c512a",
    }
    got = hpke_seal(bytes.fromhex(want["pkRm"]), bytes.fromhex(want["skEm"]), bytes.fromhex(want["info"]),
                    bytes.fromhex(want["aad"]), bytes.fromhex(want["pt"]))
    assert x_public(bytes.fromhex(want["skRm"])).hex() == want["pkRm"]
    for name, value in [("pkEm", got["enc"]), ("shared_secret", got["shared"]), ("key_schedule_context", got["context"]),
                        ("secret", got["secret"]), ("key", got["key"]), ("base_nonce", got["nonce"]), ("ct", got["ct"])]:
        assert value.hex() == want[name], f"RFC 9180 A.1 {name} differs"
    return {"source": "RFC 9180 appendix A.1.1, sequence number 0", **want}


def seal(plaintext: bytes, recipients: list[dict], label: str) -> dict:
    content_key = seed(label + " content key")[:16]
    iv = seed(label + " iv")[:12]
    to = []
    for d in recipients:
        pk = b64u_decode_strict(d["entry"]["seal"])
        wrap = hpke_seal(pk, seed(label + " ephemeral " + d["entry"]["kid"]), INFO, b"", content_key)
        # Read again by the library's own HPKE, which takes enc || ct.
        lib = hpke.Suite(hpke.KEM.X25519, hpke.KDF.HKDF_SHA256, hpke.AEAD.AES_128_GCM)
        private = X25519PrivateKey.from_private_bytes(bytes.fromhex(d["inputs"]["seal-private"]))
        assert lib.decrypt(wrap["enc"] + wrap["ct"], private, info=INFO) == content_key
        to.append({"kid": d["entry"]["kid"], "enc": b64u(wrap["enc"]), "key": b64u(wrap["ct"])})
    ct = AESGCM(content_key).encrypt(iv, plaintext, HEAD.encode("ascii"))
    return {"sealed": {"type": "sealed", "head": HEAD, "to": to, "iv": b64u(iv), "ct": b64u(ct)},
            "inputs": {"content-key": content_key.hex(), "iv": iv.hex()}}


def b64u_decode_strict(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


carol_phone = device("carol phone", "Carol's phone", ISSUED_2)
carol_10 = jws(header_for(carol), key_set_payload(carol, 10, ISSUED_2, [carol_phone], [], []), carol.seed)
inner_payload = {"type": "statement", "signer": bob.kid, "to": [alice.kid],
                 "text": "The engineer will come on 2026-12-08 between 09:00 and 11:00.", "signed": "2026-12-07T15:00:00Z"}
inner = jws(device_header(bob_phone), inner_payload, device_seed(bob_phone))
sealed_main = seal(inner["jws"].encode("ascii"), [laptop, new_phone, bob_phone], "bob to alice")


def opener(d: dict, root: Person, held: dict) -> dict:
    return {"kid": d["entry"]["kid"], "seal-private": d["inputs"]["seal-private"], "root": root.kid, "held": held["jws"]}


def seal_vectors() -> dict:
    outcome = {"signer": bob.kid, "device": "Bob's phone", "type": "statement", "text": inner_payload["text"]}
    return {
        "head": HEAD,
        "info": INFO.decode("ascii"),
        "rfc9180-a1": rfc9180_a1(),
        "inputs": sealed_main["inputs"],
        "plaintext": inner["jws"],
        "sealed": sealed_main["sealed"],
        "cases": [
            {"name": "alice-laptop", **opener(laptop, alice, bob_1), "outcome": outcome,
             "note": "Alice's laptop opens it with its seal key."},
            {"name": "alice-new-phone", **opener(new_phone, alice, bob_1), "outcome": outcome,
             "note": "Alice's new phone opens it too."},
            {"name": "bob-phone", **opener(bob_phone, bob, bob_1), "outcome": outcome,
             "note": "Bob's own phone opens what it sealed: the signer may open, though not in to."},
        ],
    }


def seal_refused() -> list[dict]:
    main = sealed_main["sealed"]
    raw_ct = bytearray(b64u_decode_strict(main["ct"]))
    raw_ct[0] ^= 0x01
    forwarded = seal(inner["jws"].encode("ascii"), [carol_phone], "alice to carol")["sealed"]
    broken = seal(tamper_signature(inner["jws"]).encode("ascii"), [laptop], "broken inside")["sealed"]
    wrong = dict(opener(laptop, alice, bob_1), **{"seal-private": phone["inputs"]["seal-private"]})
    return [
        {"name": "wrong-key", "reason": "open", "sealed": main, **wrong,
         "note": "The laptop's entry, opened with the old phone's seal key."},
        {"name": "changed-head", "reason": "head", "sealed": dict(main, head="X25519-HKDF-SHA256-AES-256-GCM"),
         **opener(laptop, alice, bob_1),
         "note": "head changed. A reader that skipped the head check would still fail: head is the associated data."},
        {"name": "changed-ct", "reason": "content", "sealed": dict(main, ct=b64u(bytes(raw_ct))),
         **opener(laptop, alice, bob_1), "note": "One bit of ct flipped."},
        {"name": "not-for-me", "reason": "not-for-me", "sealed": main, **opener(phone, alice, bob_1),
         "note": "Alice's lost phone: no entry in to has its kid."},
        {"name": "forwarded", "reason": "to", "sealed": forwarded, **opener(carol_phone, carol, bob_1),
         "note": "Alice sealed Bob's signed statement again, to Carol. It opens, and Bob's signature is good, "
                 "but Carol's root is not in to and is not the signer."},
        {"name": "broken-inside", "reason": "signature", "sealed": broken, **opener(laptop, alice, bob_1),
         "note": "It opens, but the signature of the JWS inside has one bit flipped."},
    ]


# --- 30: messages ------------------------------------------------------------------------------------

INBOX = ALICE_SIDE + "/inbox"
MSG_CAPS = {"text": 2000, "wraps": 32, "file": 1048576, "inbox": 1500000, "d1-value": 2000000, "page": 50}
FILE_AAD = b"htidp file"
RECEIPT = ("Receipt 4471\n\nRouter replaced at 1 Main Street, Springfield, on 2026-12-08.\n"
           "Paid: 120.00 USD.\n").encode("utf-8")


def message_id(label: str) -> str:
    return b64u(seed(label + " message id")[:16])


def message(label: str, kind: str, signed: str, by: dict = bob_phone, signer: Person = bob, to: Person = alice,
            **content) -> dict:
    payload = {"type": "message", "signer": signer.kid, "to": [to.kid], "id": message_id(label), "kind": kind,
               "signed": signed, **content}
    return {"payload": payload, "jws": jws(device_header(by), payload, device_seed(by))["jws"]}


def seal_file(data: bytes, label: str) -> tuple[dict, dict]:
    key, iv = seed(label + " file key")[:16], seed(label + " file iv")[:12]
    ct = AESGCM(key).encrypt(iv, data, FILE_AAD)
    meta = {"name": "receipt-4471.txt", "media-type": "text/plain; charset=utf-8", "size": len(data),
            "sha256": b64u(hashlib.sha256(data).digest()), "key": b64u(key)}
    return meta, {"iv": b64u(iv), "ct": b64u(ct)}


ALICE_AND_BOB = [laptop, new_phone, bob_phone]  # Alice's devices in key set 2, and Bob's own phone
m_text = message("text", "text", "2026-12-08T08:55:00Z", text="Running ten minutes late. Here at 09:10.")
file_meta, file_box = seal_file(RECEIPT, "receipt")
m_file = message("file", "file", "2026-12-08T11:30:00Z", text="The receipt.", file=file_meta)
m_request = message("request", "request", "2026-12-07T15:00:00Z", fields=["adr", "tel"],
                    text="Where should the engineer go, and what number should he call?")
m_retract = message("retract", "retract", "2026-12-08T08:57:00Z", retracts=m_text["payload"]["id"])


def post_of(m: dict, urgency: str, label: str, recipients=None, extra: dict | None = None) -> dict:
    sealed = seal(m["jws"].encode("ascii"), recipients or ALICE_AND_BOB, "message " + label)["sealed"]
    body = {"id": m["payload"]["id"], "kind": m["payload"]["kind"], "urgency": urgency, "sealed": sealed}
    return dict(body, **(extra or {}))


posts = {
    "text": post_of(m_text, "interrupt", "text"),
    "file": post_of(m_file, "digest", "file", extra={"file": file_box}),
    "request": post_of(m_request, "hold", "request"),
    "retract": post_of(m_retract, "hold", "retract"),
}
plain_post = {"id": message_id("plain"), "kind": "text", "urgency": "digest",
              "text": "Is the engineer still coming on Tuesday?"}
inbox_signed = signed_request("inbox", "POST", INBOX, compact(posts["text"]), bob_host,
                              int(datetime(2026, 12, 8, 8, 55, 1, tzinfo=timezone.utc).timestamp()))


def message_size() -> dict:
    """30 §7: the largest sealed message and the largest inbox body, counted from the caps."""
    full_kid = "sha256:" + b64u(bytes(32))
    ct_len = len(b64u(bytes(MAX_JWS + 16)))
    wrap = {"kid": full_kid, "enc": b64u(bytes(32)), "key": b64u(bytes(32))}
    sealed = {"type": "sealed", "head": HEAD, "to": [wrap] * MSG_CAPS["wraps"], "iv": b64u(bytes(12)), "ct": "A" * ct_len}
    box = {"iv": b64u(bytes(12)), "ct": "A" * len(b64u(bytes(MSG_CAPS["file"] + 16)))}
    body = {"id": "A" * 64, "kind": "file", "urgency": "interrupt", "sealed": sealed, "file": box}
    out = {"caps": MSG_CAPS, "max-jws": MAX_JWS, "sealed-at-the-caps": len(compact(sealed)),
           "file-at-the-caps": len(compact(box)), "inbox-at-the-caps": len(compact(body)),
           "page-of-sealed-at-the-caps": MSG_CAPS["page"] * len(compact(sealed)),
           "how": "A JWS of 16,382 bytes sealed to 32 devices, a file of 1 MiB, an id of 64 characters."}
    assert out["inbox-at-the-caps"] <= MSG_CAPS["inbox"] <= MSG_CAPS["d1-value"]
    assert out["sealed-at-the-caps"] <= 65536
    return out


def opener_of(d: dict, root: Person) -> dict:
    return {"kid": d["entry"]["kid"], "seal-private": d["inputs"]["seal-private"], "root": root.kid}


def message_vectors() -> dict:
    def outcome(m, extra=None):
        p = m["payload"]
        out = {"signer": bob.kid, "device": "Bob's phone", "id": p["id"], "kind": p["kind"]}
        for k in ("text", "fields", "retracts"):
            if k in p:
                out[k] = p[k]
        return dict(out, **(extra or {}))

    cases = []
    for name, m in [("text", m_text), ("file", m_file), ("request", m_request), ("retract", m_retract)]:
        extra = {"file": {"name": file_meta["name"], "size": file_meta["size"], "bytes": RECEIPT.decode("utf-8")}} \
            if name == "file" else None
        for who, root in [("alice-laptop", alice), ("alice-new-phone", alice), ("bob-phone", bob)]:
            d = {"alice-laptop": laptop, "alice-new-phone": new_phone, "bob-phone": bob_phone}[who]
            if name != "text" and who == "alice-new-phone":
                continue
            cases.append({"name": f"{name}-{who}", "post": name, **opener_of(d, root), "outcome": outcome(m, extra)})
    return {
        "inbox": INBOX,
        "held": {"alice": alice_2["jws"], "bob": bob_1["jws"]},
        "file-aad": FILE_AAD.decode("ascii"),
        "payloads": {"text": m_text["payload"], "file": m_file["payload"], "request": m_request["payload"],
                     "retract": m_retract["payload"]},
        "posts": posts,
        "plain": plain_post,
        "signed-request": inbox_signed,
        "cases": cases,
        "size": message_size(),
    }


def message_refused() -> dict:
    """Two lists: what Alice's host answers at the inbox (30 §5), and what her client refuses (30 §6)."""
    keyed = {"keyed": True, "kinds": ["text", "file", "request"], "urgency": "interrupt"}
    plain = {"keyed": False, "kinds": ["text", "request"], "urgency": "digest"}
    text = posts["text"]
    stale = post_of(m_text, "interrupt", "stale", recipients=[phone, bob_phone])
    changed = json.loads(json.dumps(text))
    changed["sealed"] = post_of(m_text, "interrupt", "again")["sealed"]
    host = [
        {"name": "text", "status": 202, **keyed, "body": text, "note": "A sealed text: taken."},
        {"name": "file", "status": 202, **keyed, "body": posts["file"], "note": "A sealed file: taken."},
        {"name": "retract", "status": 202, **keyed, "body": posts["retract"], "note": "retract needs no kind in policy."},
        {"name": "plain", "status": 202, **plain, "body": plain_post, "note": "Plain text where neither side is keyed."},
        {"name": "again", "status": 202, **keyed, "seen": [text], "body": text,
         "note": "The same id and the same body again: a retry. 202, and no second message."},
        {"name": "same-id-other-body", "status": 409, **keyed, "seen": [text], "body": changed,
         "note": "An id already taken, with another body."},
        {"name": "plaintext-to-keyed", "status": 422, **keyed,
         "body": dict(plain_post, urgency="interrupt"), "note": "Both sides are keyed; a plain text is refused."},
        {"name": "text-beside-sealed", "status": 422, **keyed, "body": dict(text, text="hello"),
         "note": "A sealed message with text outside the seal too."},
        {"name": "sealed-to-unkeyed", "status": 422, **plain, "body": dict(text, urgency="digest"),
         "note": "Sealed, where the connection is not keyed."},
        {"name": "kind-not-allowed", "status": 422, **dict(keyed, kinds=["text"]), "body": posts["file"],
         "note": "A file, where only text is allowed."},
        {"name": "urgency-above", "status": 422, **dict(keyed, urgency="digest"), "body": text,
         "note": "interrupt, where digest is the most allowed."},
        {"name": "signal", "status": 422, **keyed, "body": dict(text, kind="signal"),
         "note": "signal is kept for level 4."},
        {"name": "file-missing", "status": 422, **keyed, "body": {k: v for k, v in posts["file"].items() if k != "file"},
         "note": "kind file with no file member."},
        {"name": "file-on-text", "status": 422, **keyed, "body": dict(text, file=file_box),
         "note": "A file member on a text message."},
        {"name": "short-id", "status": 422, **keyed, "body": dict(text, id="abc"), "note": "An id of 3 characters."},
        {"name": "no-device-of-mine", "status": 422, **keyed, "body": stale,
         "note": "Sealed to Alice's revoked phone and Bob's phone: no device in Alice's key set 2 can open it."},
    ]
    file_bad = json.loads(json.dumps(posts["file"]))
    raw = bytearray(b64u_decode_strict(file_bad["file"]["ct"]))
    raw[0] ^= 0x01
    file_bad["file"]["ct"] = b64u(bytes(raw))
    carol_msg = message("carol", "text", "2026-12-08T09:00:00Z", by=carol_phone, signer=carol, text="Hello from Carol.")
    forwarded = post_of(dict(m_text), "interrupt", "forwarded", recipients=[carol_phone])
    lo = opener_of(laptop, alice)
    client = [
        {"name": "id-differs", "reason": "id", "post": dict(text, id=message_id("other")), **lo,
         "note": "The id outside the seal is not the id signed inside it."},
        {"name": "kind-differs", "reason": "kind", "post": dict(text, kind="request"), **lo,
         "note": "The kind outside the seal is not the kind signed inside it."},
        {"name": "file-changed", "reason": "file", "post": file_bad, **lo, "note": "One bit of the file's ct flipped."},
        {"name": "not-the-peer", "reason": "device",
         "post": post_of(carol_msg, "interrupt", "carol", recipients=[laptop]), **lo,
         "note": "Carol's signed message, posted on Bob's connection: Bob's key set does not list her phone."},
        {"name": "forwarded", "reason": "to", "post": forwarded, **opener_of(carol_phone, carol), "held": "bob",
         "note": "Bob's message to Alice, sealed again to Carol. Her root is not in to."},
    ]
    return {"carol-keys": carol_10["jws"], "host": host, "client": client}


# --- 32: Web Push (RFC 8291) ---------------------------------------------------------------------------

P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551


def p256_private(label: str):
    from cryptography.hazmat.primitives.asymmetric import ec
    d = int.from_bytes(seed(label + " p-256"), "big") % (P256_N - 1) + 1
    return ec.derive_private_key(d, ec.SECP256R1())


def p256_raw(key) -> tuple[bytes, bytes]:
    pub = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return key.private_numbers().private_value.to_bytes(32, "big"), pub


def webpush_encrypt(plaintext: bytes, ua_public: bytes, auth: bytes, as_key, salt: bytes, rs: int = 4096) -> dict:
    """RFC 8291 §3.4 and RFC 8188 §2, one record, with the library's ECDH and HKDF."""
    from cryptography.hazmat.primitives.asymmetric import ec
    _, as_public = p256_raw(as_key)
    ecdh = as_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public))
    ikm = HKDF(algorithm=hashes.SHA256(), length=32, salt=auth,
               info=b"WebPush: info\x00" + ua_public + as_public).derive(ecdh)
    cek = HKDF(algorithm=hashes.SHA256(), length=16, salt=salt, info=b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(algorithm=hashes.SHA256(), length=12, salt=salt, info=b"Content-Encoding: nonce\x00").derive(ikm)
    ct = AESGCM(cek).encrypt(nonce, plaintext + b"\x02", None)
    header = salt + rs.to_bytes(4, "big") + bytes([len(as_public)]) + as_public
    return {"ecdh": ecdh, "ikm": ikm, "cek": cek, "nonce": nonce, "header": header, "body": header + ct}


def rfc8291_example() -> dict:
    """RFC 8291 §5 and appendix A, copied from the RFC's text with the line breaks and spaces taken out."""
    want = {
        "plaintext": "V2hlbiBJIGdyb3cgdXAsIEkgd2FudCB0byBiZSBhIHdhdGVybWVsb24",
        "as_public": "BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8",
        "as_private": "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw",
        "ua_public": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
        "ua_private": "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94",
        "salt": "DGv6ra1nlYgDCS1FRnbzlw",
        "auth_secret": "BTBZMqHH6r4Tts7J_aSIgg",
        "ecdh_secret": "kyrL1jIIOHEzg3sM2ZWRHDRB62YACZhhSlknJ672kSs",
        "PRK_key": "Snr3JMxaHVDXHWJn5wdC52WjpCtd2EIEGBykDcZW32k",
        "key_info": "V2ViUHVzaDogaW5mbwAEJXGyvs3942BVGq8e0PTNNmwRzr5VX4m8t7GGpTM5FzFo7OLr4BhZe9MEebhuPI-OztV3"
                    "ylkYfpJGmQ22ggCLDgT-M_SrDepxkU21WCP3O1SUj0EwbZIHMtu5pZpTKGSCIA5Zent7wmC6HCJ5mFgJkuk5cwAvMBKiiujwa7t45ewP",
        "IKM": "S4lYMb_L0FxCeq0WhDx813KgSYqU26kOyzWUdsXYyrg",
        "PRK": "09_eUZGrsvxChDCGRCdkLiDXrReGOEVeSCdCcPBSJSc",
        "cek_info": "Q29udGVudC1FbmNvZGluZzogYWVzMTI4Z2NtAA",
        "CEK": "oIhVW04MRdy2XN9CiKLxTg",
        "nonce_info": "Q29udGVudC1FbmNvZGluZzogbm9uY2UA",
        "NONCE": "4h_95klXJ5E_qnoN",
        "header": "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8",
        "padded": "V2hlbiBJIGdyb3cgdXAsIEkgd2FudCB0byBiZSBhIHdhdGVybWVsb24C",
        "ciphertext": "8pfeW0KbunFT06SuDKoJH9Ql87S1QUrdirN6GcG7sFz1y1sqLgVi1VhjVkHsUoEsbI_0LpXMuGvnzQ",
        "body": "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml"
                "mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT"
                "pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN",
    }
    from cryptography.hazmat.primitives.asymmetric import ec
    raw = {k: b64u_decode_strict(v) for k, v in want.items()}
    as_key = ec.derive_private_key(int.from_bytes(raw["as_private"], "big"), ec.SECP256R1())
    assert p256_raw(as_key)[1] == raw["as_public"]
    got = webpush_encrypt(raw["plaintext"], raw["ua_public"], raw["auth_secret"], as_key, raw["salt"])
    for name, value in [("ecdh_secret", got["ecdh"]), ("IKM", got["ikm"]), ("CEK", got["cek"]), ("NONCE", got["nonce"]),
                        ("header", got["header"]), ("body", got["body"])]:
        assert value == raw[name], f"RFC 8291 {name} differs"
    assert len(raw["body"]) == 86 + len(raw["plaintext"]) + 1 + 16  # header, plaintext, delimiter, tag: 144
    return {"source": "RFC 8291 section 5 and appendix A", "record-size": 4096, **want}


def push_vectors() -> dict:
    ua = p256_private("alice laptop push subscription")
    ua_private, ua_public = p256_raw(ua)
    auth = seed("alice laptop push auth")[:16]
    as_key = p256_private("a.example push message 1")
    salt = seed("a.example push salt 1")[:16]
    notice = compact({"type": "notice", "connection": "k1", "urgency": "interrupt", "seq": 41,
                      "at": "2026-12-08T08:55:02Z"})
    got = webpush_encrypt(notice, ua_public, auth, as_key, salt)
    vapid = p256_private("a.example vapid")
    return {
        "rfc8291": rfc8291_example(),
        "cases": [{
            "name": "interrupt", "plaintext": notice.decode("utf-8"),
            "ua-private": b64u(ua_private), "ua-public": b64u(ua_public), "auth": b64u(auth),
            "as-private": b64u(p256_raw(as_key)[0]), "as-public": b64u(p256_raw(as_key)[1]), "salt": b64u(salt),
            "record-size": 4096, "body": b64u(got["body"]),
            "headers": {"Content-Encoding": "aes128gcm", "TTL": "86400", "Urgency": "high"},
            "note": "A notice to Alice's laptop: a message on connection k1 at interrupt. Nothing of the message.",
        }],
        "vapid-public": b64u(p256_raw(vapid)[1]),
    }


# --- write ------------------------------------------------------------------------------------------


def write(name: str, value) -> None:
    text = json.dumps(value, indent=2, ensure_ascii=False) + "\n"
    (HERE / name).write_text(text, encoding="utf-8")
    print(f"wrote vectors/{name}")


def main() -> None:
    zero = bytes(32)
    people = [("zero", zero), ("alice", alice.entropy), ("bob", bob.entropy)]
    write("phrase.json", {
        "wordlist-sha256": hashlib.sha256((HERE / "bip39-english.txt").read_bytes()).hexdigest(),
        "pkcs8-prefix": PKCS8_PREFIX.hex(),
        "cases": [{
            "name": name,
            "entropy": entropy.hex(),
            "checksum": f"{hashlib.sha256(entropy).digest()[0]:02x}",
            "phrase": phrase_of(entropy),
            "root-seed": root_seed(entropy).hex(),
            "pkcs8": pkcs8_of(root_seed(entropy)).hex(),
            "root": b64u(ed_public(root_seed(entropy))),
            "kid": kid(ed_public(root_seed(entropy))),
        } for name, entropy in people],
    })

    words = alice.phrase.split()
    good_last = words[-1]
    # The first word of the list, in the last place, whose checksum then fails.
    for w in WORDS:
        bits = 0
        for x in words[:-1] + [w]:
            bits = bits << 11 | WORDS.index(x)
        if w != good_last and hashlib.sha256((bits >> 8).to_bytes(32, "big")).digest()[0] != bits & 0xFF:
            bad_last = w
            break
    write("phrase-refused.json", {"cases": [
        {"name": "checksum", "reason": "checksum", "phrase": " ".join(words[:-1] + [bad_last]),
         "note": f"Alice's phrase with its last word changed from {good_last} to {bad_last}."},
        {"name": "unknown-word", "reason": "word", "phrase": " ".join(["htidp"] + words[1:]),
         "note": "The first word is not in the list."},
        {"name": "short", "reason": "count", "phrase": " ".join(words[:23]),
         "note": "23 words."},
        {"name": "twelve", "reason": "count",
         "phrase": "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about",
         "note": "A good 12-word BIP39 phrase. A phrase here is 24 words."},
    ]})

    write("key-set.json", {
        "inputs": {
            "alice-root-seed": alice.seed.hex(),
            "devices": {"phone": phone["inputs"], "laptop": laptop["inputs"], "new-phone": new_phone["inputs"]},
            "host-key-seed": alice_host["inputs"]["seed"],
            "bob-root-seed": bob.seed.hex(),
            "bob-devices": {"phone": bob_phone["inputs"]},
            "bob-host-key-seed": bob_host["inputs"]["seed"],
        },
        "cases": [
            {"name": "alice-1", "note": "Alice's first key set.", **alice_1},
            {"name": "alice-2", "note": "After recovery: the new phone added, the lost phone revoked.", **alice_2},
            {"name": "bob-1", "note": "Bob's first key set.", **bob_1},
        ],
    })
    write("key-set-refused.json", {"cases": refused_key_sets()})
    write("seq.json", {"cases": seq_cases})
    write("signed-request.json", {"cases": requests})
    write("signed-response.json", {"cases": responses})
    write("safety-number.json", {"cases": [
        {"name": "alice-bob", "a": b64u(alice.root), "b": b64u(bob.root), **safety_number(alice.root, bob.root)},
    ]})
    write("size.json", budget())

    write("vouch.json", {
        "inputs": {"acme-root-seed": acme.seed.hex(), "acme-devices": {"desk": acme_desk["inputs"]},
                   "other-root-seed": other.seed.hex(), "carol-root-seed": carol.seed.hex(),
                   "dana-root-seed": dana.seed.hex(), "erin-root-seed": erin.seed.hex()},
        "roots": {name: {"key": b64u(p.root), "kid": p.kid}
                  for name, p in [("acme", acme), ("other", other), ("alice", alice), ("bob", bob), ("carol", carol),
                                  ("dana", dana), ("erin", erin)]},
        "org-files": org_files,
        "cases": vouch_cases,
        "size": vouch_size(),
    })
    write("vouch-refused.json", {"cases": vouch_refused()})
    write("sign.json", sign_vectors())
    write("sign-refused.json", {"cases": sign_refused()})
    write("seal.json", seal_vectors())
    write("seal-refused.json", {"carol-keys": carol_10["jws"], "cases": seal_refused()})
    write("message.json", message_vectors())
    write("message-refused.json", message_refused())
    write("push.json", push_vectors())


if __name__ == "__main__":
    main()
