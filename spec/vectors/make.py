# /// script
# requires-python = ">=3.11"
# dependencies = ["cryptography>=50"]
# ///
"""Write the test vectors of levels 2 to 4 (20 to 23, 30 to 32, 40 and 41) into spec/vectors/.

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


# --- 40, 41: calls, replies, relay credentials and the data channel ----------------------------------

CALL_CAPS = {"sdp": 8192, "fresh": 60, "frame": MAX_JWS, "chunk": 16384, "channel-file": 67108864,
             "properties": 12, "values": 10, "turn-ttl": 86400}
FINGERPRINT_BOB = "E6:55:9D:62:43:2A:17:56:AF:9D:C5:07:CF:33:76:8D:33:A8:36:0B:CD:E1:6A:99:94:52:29:A6:88:D3:23:7B"
FINGERPRINT_ALICE = "85:3A:C4:0F:F1:FE:CB:90:82:6E:A6:E3:E0:60:35:31:5A:15:FE:12:8F:68:D2:20:52:18:99:F8:3A:BF:81:19"


def sdp(text: str) -> str:
    """Fixed SDP text, one line per source line, with CRLF line ends as browsers write them."""
    return "".join(line.strip() + "\r\n" for line in text.strip().split("\n"))


RTCP_FB = """a=rtcp-fb:{pt} goog-remb
a=rtcp-fb:{pt} transport-cc
a=rtcp-fb:{pt} ccm fir
a=rtcp-fb:{pt} nack
a=rtcp-fb:{pt} nack pli"""


def av_sdp(o: str, setup: str, ufrag: str, pwd: str, fp: str, mdns: str, ip: str, port: int, stream: str,
           audio: str, video: str, ssrc: list[int], cname: str) -> str:
    """A browser's offer or answer for audio, video and the data channel, after gathering ended:
    shaped as Chrome writes it, with codecs trimmed by setCodecPreferences."""
    ice = f"""a=ice-ufrag:{ufrag}
a=ice-pwd:{pwd}
a=ice-options:trickle
a=fingerprint:sha-256 {fp}
a=setup:{setup}"""
    return sdp(f"""v=0
o=- {o} 2 IN IP4 127.0.0.1
s=-
t=0 0
a=group:BUNDLE 0 1 2
a=extmap-allow-mixed
a=msid-semantic: WMS {stream}
m=audio {port} UDP/TLS/RTP/SAVPF 111 63 9 0 8 13 110 126
c=IN IP4 {ip}
a=rtcp:9 IN IP4 0.0.0.0
a=candidate:1467250027 1 udp 2122260223 {mdns}.local {port} typ host generation 0 network-id 1 network-cost 10
a=candidate:842163049 1 udp 1686052607 {ip} {port} typ srflx raddr 0.0.0.0 rport 0 generation 0 network-id 1 network-cost 10
a=end-of-candidates
{ice}
a=mid:0
a=extmap:1 urn:ietf:params:rtp-hdrext:ssrc-audio-level
a=extmap:2 http://www.webrtc.org/experiments/rtp-hdrext/abs-send-time
a=extmap:3 http://www.ietf.org/id/draft-holmer-rmcat-transport-wide-cc-extensions-01
a=extmap:4 urn:ietf:params:rtp-hdrext:sdes:mid
a=sendrecv
a=msid:{stream} {audio}
a=rtcp-mux
a=rtcp-rsize
a=rtpmap:111 opus/48000/2
a=rtcp-fb:111 transport-cc
a=fmtp:111 minptime=10;useinbandfec=1
a=rtpmap:63 red/48000/2
a=fmtp:63 111/111
a=rtpmap:9 G722/8000
a=rtpmap:0 PCMU/8000
a=rtpmap:8 PCMA/8000
a=rtpmap:13 CN/8000
a=rtpmap:110 telephone-event/48000
a=rtpmap:126 telephone-event/8000
a=ssrc:{ssrc[0]} cname:{cname}
a=ssrc:{ssrc[0]} msid:{stream} {audio}
m=video {port} UDP/TLS/RTP/SAVPF 96 97 98 99 45 46
c=IN IP4 {ip}
a=rtcp:9 IN IP4 0.0.0.0
{ice}
a=mid:1
a=extmap:14 urn:ietf:params:rtp-hdrext:toffset
a=extmap:2 http://www.webrtc.org/experiments/rtp-hdrext/abs-send-time
a=extmap:13 urn:3gpp:video-orientation
a=extmap:3 http://www.ietf.org/id/draft-holmer-rmcat-transport-wide-cc-extensions-01
a=extmap:4 urn:ietf:params:rtp-hdrext:sdes:mid
a=sendrecv
a=msid:{stream} {video}
a=rtcp-mux
a=rtcp-rsize
a=rtpmap:96 VP8/90000
{RTCP_FB.format(pt=96)}
a=rtpmap:97 rtx/90000
a=fmtp:97 apt=96
a=rtpmap:98 VP9/90000
{RTCP_FB.format(pt=98)}
a=fmtp:98 profile-id=0
a=rtpmap:99 rtx/90000
a=fmtp:99 apt=98
a=rtpmap:45 AV1/90000
{RTCP_FB.format(pt=45)}
a=fmtp:45 level-idx=5;profile=0;tier=0
a=rtpmap:46 rtx/90000
a=fmtp:46 apt=45
a=ssrc-group:FID {ssrc[1]} {ssrc[2]}
a=ssrc:{ssrc[1]} cname:{cname}
a=ssrc:{ssrc[1]} msid:{stream} {video}
a=ssrc:{ssrc[2]} cname:{cname}
a=ssrc:{ssrc[2]} msid:{stream} {video}
m=application {port} UDP/DTLS/SCTP webrtc-datachannel
c=IN IP4 {ip}
{ice}
a=mid:2
a=sctp-port:5000
a=max-message-size:262144
""")


def data_sdp(o: str, setup: str, ufrag: str, pwd: str, fp: str, mdns: str, ip: str, port: int) -> str:
    """Companion mode: the data channel and no media (40 §8)."""
    return sdp(f"""v=0
o=- {o} 2 IN IP4 127.0.0.1
s=-
t=0 0
a=group:BUNDLE 0
a=extmap-allow-mixed
a=msid-semantic: WMS
m=application {port} UDP/DTLS/SCTP webrtc-datachannel
c=IN IP4 {ip}
a=candidate:2779465311 1 udp 2122260223 {mdns}.local {port} typ host generation 0 network-id 1 network-cost 10
a=candidate:3346012453 1 udp 1686052607 {ip} {port} typ srflx raddr 0.0.0.0 rport 0 generation 0 network-id 1 network-cost 10
a=end-of-candidates
a=ice-ufrag:{ufrag}
a=ice-pwd:{pwd}
a=ice-options:trickle
a=fingerprint:sha-256 {fp}
a=setup:{setup}
a=mid:0
a=sctp-port:5000
a=max-message-size:262144
""")


# Call 1: Bob's phone calls Alice with audio and video; her laptop answers; Bob hangs up.
SDP_OFFER = av_sdp("4192575890392856673", "actpass", "2Ojb", "2OjbYobPWxHS37iyfVhxHPgC", FINGERPRINT_BOB,
                   "29c1b289-e752-4195-b362-e44f54e05470", "203.0.113.7", 54321,
                   "ca0df2c9-5aa1-44c1-90ff-2ff3c8f967fd", "153812ae-5fea-4b73-a011-bf28bd7cea93",
                   "2396a125-6ac4-41c6-849c-931ddb8018bd", [3871799395, 3617537542, 3816080402], "NOwjyuESBD34rNfe")
SDP_ANSWER = av_sdp("3120046838619974858", "active", "BmxQ", "hgEZ3CJaW4nqAOo6qArH8skJ", FINGERPRINT_ALICE,
                    "b5f2031e-b62e-47c6-9382-87b38f83afea", "198.51.100.23", 61002,
                    "e341fcc4-8893-4e25-b895-6254b5b7de15", "91855ace-33ec-4bbb-8db6-73546dd7be3c",
                    "51cc8534-e74a-4cc7-91b9-4c3ae969b5c8", [410491717, 2864434397, 4022250974], "BXrHRZLzUHGX0KHt")
# Call 2, companion mode: Alice's laptop calls Bob's phone with the data channel only.
SDP_DATA_OFFER = data_sdp("1173481169112907445", "actpass", "WVMc", "trysCVIp6iZdq6Noe2cVSNjc", FINGERPRINT_ALICE,
                          "600f3662-5f55-454b-89f1-df7a5d4382e4", "198.51.100.23", 61010)
SDP_DATA_ANSWER = data_sdp("1648599307860449979", "active", "TvdF", "kb5W7OUP2gatkgishp0Dcbey", FINGERPRINT_BOB,
                           "3f86ed92-8a78-41ed-884c-1051b81f6bd5", "203.0.113.7", 54330)


def call_id(label: str) -> str:
    return b64u(seed(label + " call id")[:16])


CALL_1, CALL_2 = call_id("call 1"), call_id("call 2")


def signal(label: str, step: str, call: str, signed: str, by: dict, signer: Person, to: Person, **content) -> dict:
    return message("signal " + label, "signal", signed, by=by, signer=signer, to=to, call=call, step=step, **content)


BOB_AND_ALICE = [bob_phone, laptop, new_phone]  # Bob's devices, and Alice's own: for what Alice sends Bob
s_offer = signal("offer", "offer", CALL_1, "2026-12-08T18:00:00Z", bob_phone, bob, alice,
                 media=["audio", "video", "data"], sdp=SDP_OFFER)
s_answer = signal("answer", "answer", CALL_1, "2026-12-08T18:00:09Z", laptop, alice, bob, sdp=SDP_ANSWER)
s_hangup = signal("hangup", "hangup", CALL_1, "2026-12-08T18:04:21Z", bob_phone, bob, alice, seconds=250)
s_data_offer = signal("data offer", "offer", CALL_2, "2026-12-08T19:30:00Z", laptop, alice, bob,
                      media=["data"], sdp=SDP_DATA_OFFER)
s_data_answer = signal("data answer", "answer", CALL_2, "2026-12-08T19:30:05Z", bob_phone, bob, alice,
                       sdp=SDP_DATA_ANSWER)
ALICE_ADR = {"type": ["h-adr"], "properties": {"street-address": ["1 Main Street"], "locality": ["Springfield"],
                                                "region": ["IL"], "postal-code": ["62701"], "country-name": ["USA"]},
             "value": "1 Main Street, Springfield, IL, 62701, USA"}
m_reply = message("reply", "reply", "2026-12-08T18:02:00Z", by=laptop, signer=alice, to=bob,
                  replies=m_request["payload"]["id"], properties={"adr": [ALICE_ADR], "tel": ["+15555550100"]})
call_posts = {
    "offer": post_of(s_offer, "interrupt", "signal offer"),
    "answer": post_of(s_answer, "hold", "signal answer", recipients=BOB_AND_ALICE),
    "hangup": post_of(s_hangup, "hold", "signal hangup"),
    "data-offer": post_of(s_data_offer, "interrupt", "signal data offer", recipients=BOB_AND_ALICE),
    "data-answer": post_of(s_data_answer, "hold", "signal data answer"),
    "reply": post_of(m_reply, "digest", "reply", recipients=BOB_AND_ALICE),
}


def unix(t: str) -> int:
    return int(datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())


def at(t: str, plus: int) -> str:
    return datetime.fromtimestamp(unix(t) + plus, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def signal_tries() -> dict:
    """40 §6: decision 180's schedule, cut off 60 seconds after the host stored the message."""
    tries, gap, t = [0], 5, 0
    while t + gap <= CALL_CAPS["fresh"]:
        t += gap
        tries.append(t)
        gap *= 2
    return {"tries": tries, "stop": CALL_CAPS["fresh"], "then": {"delivery": "failed", "reason": "timeout"}}


def signal_size() -> dict:
    """40 §4: how much room a signed offer leaves for its SDP, and the worst an SDP of 8,192 characters
    needs. An offer at the caps: one root in to, an id and a call of 64 characters, three media."""
    header = b64u(compact(device_header(bob_phone)))
    payload = {"type": "message", "signer": bob.kid, "to": [alice.kid], "id": "A" * 64, "kind": "signal",
               "signed": "2026-12-08T18:00:00Z", "call": "A" * 64, "step": "offer",
               "media": ["audio", "video", "data"], "sdp": ""}
    room_b64 = MAX_JWS - len(header) - 2 - len(b64u(bytes(64)))
    room = room_b64 * 3 // 4
    without = len(compact(payload))
    lines = CALL_CAPS["sdp"] // len("v=0\r\n")
    worst = CALL_CAPS["sdp"] + 2 * lines  # each CR LF becomes \r\n in JSON: two bytes more per line
    out = {"header-b64": len(header), "payload-room": room, "payload-without-sdp": without,
           "sdp-room": room - without, "sdp-cap": CALL_CAPS["sdp"], "sdp-worst-escaped": worst,
           "how": "The room is what a JWS of 16,382 bytes leaves after the header and an Ed25519 signature, "
                  "in bytes before base64url. The worst SDP is all lines of 3 characters and CR LF."}
    assert worst <= out["sdp-room"]
    for m in (s_offer, s_answer, s_data_offer, s_data_answer):
        assert len(m["jws"]) <= MAX_JWS and len(m["payload"]["sdp"]) <= CALL_CAPS["sdp"]
    return out


def glare() -> dict:
    """40 §7: two offers cross; the lower call id, in ASCII order, wins. These two ids sort one way as
    text and the other way as the bytes they encode."""
    def first(label: str, char: str) -> str:
        n = 0
        while not call_id(f"{label} {n}").startswith(char):
            n += 1
        return call_id(f"{label} {n}")
    a, b = first("glare alice", "9"), first("glare bob", "A")
    assert a < b and b64u_decode_strict(a) > b64u_decode_strict(b)
    return {"alice-call": a, "bob-call": b, "winner": a, "loser": b,
            "note": "Alice's call wins: '9' is 0x39 and 'A' is 0x41. Compared as decoded bytes, Bob's would win; "
                    "the rule compares the strings."}


TURN_SECRET = "htidp vector: turn shared secret"
TURN_ID = "Qm4tX8"
TURN_NOW = "2026-12-08T18:00:00Z"
TURN_URLS = ["turn:turn.a.example:3478?transport=udp", "turn:turn.a.example:3478?transport=tcp",
             "turns:turn.a.example:443?transport=tcp"]


def turn() -> dict:
    """40 §9. The shared-secret scheme of draft-uberti-behave-turn-rest-00, as coturn's
    use-auth-secret takes it."""
    expiry = unix(TURN_NOW) + CALL_CAPS["turn-ttl"]
    username = f"{expiry}:{TURN_ID}"
    credential = b64(hmac.new(TURN_SECRET.encode("utf-8"), username.encode("ascii"), hashlib.sha1).digest())
    return {
        "sources": ["draft-uberti-behave-turn-rest-00, section 2.2",
                    "coturn README.turnserver, --use-auth-secret and --static-auth-secret"],
        "secret": TURN_SECRET, "id": TURN_ID, "now": TURN_NOW, "now-unix": unix(TURN_NOW), "ttl": CALL_CAPS["turn-ttl"],
        "username": username, "credential": credential, "expires": at(TURN_NOW, CALL_CAPS["turn-ttl"]),
        "ice-servers": [{"urls": ["stun:turn.a.example:3478"]},
                        {"urls": TURN_URLS, "username": username, "credential": credential}],
    }


def call_vectors() -> dict:
    lo, np, bp = opener_of(laptop, alice), opener_of(new_phone, alice), opener_of(bob_phone, bob)
    offer_at = s_offer["payload"]["signed"]

    def case(name, post, opener, held, direction, now, outcome, **extra):
        return {"name": name, "post": post, **opener, "held": held, "direction": direction, "now": now,
                "outcome": outcome, **extra}

    cases = [
        case("offer-alice-laptop", "offer", lo, "bob", "in", at(offer_at, 2), "ring",
             note="Fresh, at interrupt, and the laptop is in no call: it rings."),
        case("offer-alice-new-phone", "offer", np, "bob", "in", at(offer_at, 2), "ring",
             note="Every device of Alice's rings."),
        case("offer-bob-phone", "offer", bp, "bob", "out", at(offer_at, 1), "ignore", **{"signed-offer": True},
             note="Bob's own offer, from the conversation: the phone that made it already knows."),
        case("offer-stale", "offer", lo, "bob", "in", at(offer_at, 61), "missed",
             note="Opened 61 seconds after it was signed: a missed call, and no ring."),
        case("offer-busy", "offer", lo, "bob", "in", at(offer_at, 2), "busy", busy=True,
             note="The laptop is already in a call: it sends busy, and does not ring."),
        case("answer-bob-phone", "answer", bp, "alice", "in", at(offer_at, 10), "connect", **{"signed-offer": True},
             note="Bob's phone signed the offer: it hands the answer's SDP to its browser."),
        case("answer-alice-new-phone", "answer", np, "alice", "out", at(offer_at, 10), "stop-ringing",
             note="Alice's laptop answered: her new phone stops ringing."),
        case("hangup-alice-laptop", "hangup", lo, "bob", "in", at(offer_at, 262), "ended",
             note="Bob hung up after 250 seconds connected."),
        case("data-offer-bob-phone", "data-offer", bp, "alice", "in", at("2026-12-08T19:30:00Z", 1), "ring",
             note="Companion mode: data only. It rings the same way."),
        case("data-answer-alice-laptop", "data-answer", lo, "bob", "in", at("2026-12-08T19:30:00Z", 6), "connect",
             **{"signed-offer": True}, note="The laptop made the offer."),
        case("data-answer-alice-new-phone", "data-answer", np, "bob", "in", at("2026-12-08T19:30:00Z", 6), "ignore",
             note="Alice's new phone did not make this call: it ignores the answer."),
    ]
    reply_cases = [
        {"name": "reply-bob-phone", "post": "reply", **bp, "held": "alice",
         "requests": {m_request["payload"]["id"]: m_request["payload"]["fields"]},
         "outcome": {"replies": m_request["payload"]["id"], "properties": m_reply["payload"]["properties"]},
         "note": "Bob's phone opens Alice's reply to his request for her address and number."},
    ]
    return {
        "inboxes": {"alice": INBOX, "bob": BOB_SIDE + "/inbox"},
        "posted-to": {"offer": "alice", "answer": "bob", "hangup": "alice", "data-offer": "bob",
                      "data-answer": "alice", "reply": "bob"},
        "held": {"alice": alice_2["jws"], "bob": bob_1["jws"]},
        "caps": CALL_CAPS,
        "payloads": {"offer": s_offer["payload"], "answer": s_answer["payload"], "hangup": s_hangup["payload"],
                     "data-offer": s_data_offer["payload"], "data-answer": s_data_answer["payload"],
                     "reply": m_reply["payload"], "request": m_request["payload"]},
        "jws": {"reply": m_reply["jws"]},
        "posts": call_posts,
        "cases": cases,
        "replies": reply_cases,
        "tries": signal_tries(),
        "size": signal_size(),
        "glare": glare(),
        "turn": turn(),
    }


def call_refused() -> dict:
    """What a level 4 host takes or refuses at the inbox (30 §5 as 40 §5 extends it), and what a
    level 4 client refuses once the seal opens (40 §10, 41 §3)."""
    calls = {"keyed": True, "kinds": ["text", "signal"], "urgency": "interrupt"}
    offer = call_posts["offer"]
    plain_signal = {"id": message_id("plain signal"), "kind": "signal", "urgency": "interrupt"}
    host = [
        {"name": "offer", "status": 202, **calls, "body": offer, "note": "signal is listed, and the connection is keyed."},
        {"name": "hangup", "status": 202, **calls, "body": call_posts["hangup"], "note": "A hangup at hold."},
        {"name": "kind-not-allowed", "status": 422, **dict(calls, kinds=["text"]), "body": offer,
         "note": "Alice has not listed signal for Bob: he may not call her."},
        {"name": "plain", "status": 422, **calls, "body": plain_signal,
         "note": "A signal in clear, with no seal, on a keyed connection."},
        {"name": "unkeyed", "status": 422, **dict(calls, keyed=False), "body": offer,
         "note": "signal is listed, but the connection is not keyed: calls need keys on both sides."},
        {"name": "unkeyed-plain", "status": 422, **dict(calls, keyed=False), "body": plain_signal,
         "note": "Nor in clear where the connection is not keyed."},
        {"name": "reply", "status": 202, "keyed": True, "kinds": ["text"], "urgency": "digest", "body": call_posts["reply"],
         "note": "A reply needs no entry in the policy, on a keyed connection."},
        {"name": "reply-unkeyed", "status": 422, "keyed": False, "kinds": ["text", "request"], "urgency": "digest",
         "body": {"id": message_id("plain reply"), "kind": "reply", "urgency": "digest", "text": "1 Main Street"},
         "note": "There is no plain reply: on a connection that is not keyed the answer is a text or a share."},
    ]

    def bad_offer(label: str, **change) -> dict:
        content = {k: v for k, v in s_offer["payload"].items()
                   if k not in ("type", "signer", "to", "id", "kind", "signed")}
        content.update(change)
        m = signal(label, content.pop("step"), content.pop("call"), s_offer["payload"]["signed"], bob_phone, bob, alice,
                   **content)
        return post_of(m, "interrupt", "signal " + label)

    no_fp = "".join(line + "\r\n" for line in SDP_OFFER.split("\r\n")[:-1] if not line.startswith("a=fingerprint:"))
    middle = SDP_OFFER.index("\r\nm=video")  # one line in the middle ends in LF alone
    bare_lf = SDP_OFFER[:middle] + "\n" + SDP_OFFER[middle + 2:]
    asked_tel = message("reply asked tel", "reply", "2026-12-08T18:02:30Z", by=laptop, signer=alice, to=bob,
                        replies=m_request["payload"]["id"], properties={"email": ["alice@a.example"]})
    unknown = message("reply unknown", "reply", "2026-12-08T18:02:40Z", by=laptop, signer=alice, to=bob,
                      replies=m_text["payload"]["id"], properties={"tel": ["+15555550100"]})
    lo, bp = opener_of(laptop, alice), opener_of(bob_phone, bob)
    requests = {m_request["payload"]["id"]: m_request["payload"]["fields"]}
    client = [
        {"name": "media-differs", "reason": "signal", "post": bad_offer("media differs", media=["audio", "data"]), **lo,
         "held": "bob", "note": "media says audio and data; the SDP has a video section too."},
        {"name": "no-fingerprint", "reason": "signal", "post": bad_offer("no fingerprint", sdp=no_fp), **lo,
         "held": "bob", "note": "An SDP with no a=fingerprint line: nothing would tie the media to Bob's phone."},
        {"name": "bare-lf", "reason": "signal", "post": bad_offer("bare lf", sdp=bare_lf), **lo, "held": "bob",
         "note": "One line in the middle, before m=video, ends in LF alone; SDP lines end in CR LF."},
        {"name": "no-data", "reason": "signal", "post": bad_offer("no data", media=["audio", "video"]), **lo,
         "held": "bob", "note": "media leaves out data: every call has the data channel."},
        {"name": "reply-not-asked", "reason": "reply",
         "post": post_of(asked_tel, "digest", "reply asked tel", recipients=BOB_AND_ALICE), **bp, "held": "alice",
         "requests": requests, "note": "The request asked for adr and tel; the reply gives email."},
        {"name": "reply-unknown", "reason": "reply",
         "post": post_of(unknown, "digest", "reply unknown", recipients=BOB_AND_ALICE), **bp, "held": "alice",
         "requests": requests, "note": "replies names Bob's text, not a request of his."},
    ]
    return {"host": host, "client": client}


CHANNEL_FILE = b"".join(seed(f"channel file {i}") for i in range(625))  # 20,000 bytes: two chunks


def data_vectors() -> dict:
    """41: frames on the data channel of call 1, between Bob's phone and Alice's laptop."""
    text = message("channel text", "text", "2026-12-08T18:01:30Z", text="Here is the photo of the old router.")
    meta = {"name": "router-4471.bin", "media-type": "application/octet-stream", "size": len(CHANNEL_FILE),
            "sha256": b64u(hashlib.sha256(CHANNEL_FILE).digest())}
    header = message("channel file", "file", "2026-12-08T18:01:40Z", file=meta)
    keyed = message("channel file with a key", "file", "2026-12-08T18:02:20Z",
                    file=meta | {"key": b64u(seed("channel file key")[:16])})
    step = CALL_CAPS["chunk"]
    chunks = [b64u(CHANNEL_FILE[i:i + step]) for i in range(0, len(CHANNEL_FILE), step)]
    carol_text = message("channel carol", "text", "2026-12-08T18:01:50Z", by=carol_phone, signer=carol,
                         text="Hello from Carol.")
    bad = bytearray(CHANNEL_FILE[step:])
    bad[0] ^= 0x01

    def padded(label: str, length: int) -> dict:
        """A good text frame of exactly `length` bytes, filled out by a member no reader knows."""
        n = 0
        while len((m := message(label, "text", "2026-12-08T18:02:10Z", text="A long one.", pad="x" * n))["jws"]) < length:
            n += 1
        assert len(m["jws"]) == length
        return m

    at_cap, over_cap = padded("channel at the cap", CALL_CAPS["frame"]), padded("channel over the cap", CALL_CAPS["frame"] + 1)
    lo = opener_of(laptop, alice)
    assert len(text["jws"]) <= CALL_CAPS["frame"] and len(chunks) == 2
    frames = [
        {"name": "text", "frames": [text["jws"]], **lo, "held": "bob",
         "outcome": [{"show": {"signer": bob.kid, "device": "Bob's phone", "id": text["payload"]["id"], "kind": "text",
                               "text": text["payload"]["text"]}}],
         "note": "One text frame: a compact JWS, signed by Bob's phone, not sealed."},
        {"name": "file", "frames": [header["jws"]] + [{"binary": c} for c in chunks], **lo, "held": "bob",
         "outcome": [{"show": {"signer": bob.kid, "device": "Bob's phone", "id": header["payload"]["id"], "kind": "file",
                               "file": {"name": meta["name"], "size": meta["size"], "sha256": meta["sha256"]}}}],
         "note": "A file header, then its bytes in binary frames of at most 16,384 bytes; the hash is checked at the end."},
        {"name": "reply", "frames": [m_reply["jws"]], **opener_of(bob_phone, bob), "held": "alice",
         "requests": {m_request["payload"]["id"]: m_request["payload"]["fields"]},
         "outcome": [{"show": {"signer": alice.kid, "device": "Alice's laptop", "id": m_reply["payload"]["id"],
                               "kind": "reply", "replies": m_request["payload"]["id"],
                               "properties": m_reply["payload"]["properties"]}}],
         "note": "Alice's reply, the same bytes that call.json seals for the inbox, sent on the channel instead."},
        {"name": "again", "frames": [text["jws"], text["jws"]], **lo, "held": "bob",
         "outcome": [{"show": {"signer": bob.kid, "device": "Bob's phone", "id": text["payload"]["id"], "kind": "text",
                               "text": text["payload"]["text"]}}, {"ignore": "seen"}],
         "note": "An id already shown is ignored."},
        {"name": "signal", "frames": [s_hangup["jws"]], **lo, "held": "bob", "outcome": [{"ignore": "kind"}],
         "note": "A signal on the channel is ignored: signals go through the inbox."},
        {"name": "carol", "frames": [carol_text["jws"]], **lo, "held": "bob", "outcome": [{"refuse": "device"}],
         "note": "Carol's signed text, sent on Bob's channel: Bob's key set does not list her phone."},
        {"name": "at-the-cap", "frames": [at_cap["jws"]], **lo, "held": "bob",
         "outcome": [{"show": {"signer": bob.kid, "device": "Bob's phone", "id": at_cap["payload"]["id"], "kind": "text",
                               "text": at_cap["payload"]["text"]}}],
         "note": "A good text frame of exactly 16,382 bytes, filled out by the unknown member pad."},
        {"name": "too-long", "frames": [over_cap["jws"]], **lo, "held": "bob",
         "outcome": [{"refuse": "form"}],
         "note": "The same, one byte longer: 16,383 bytes. Signed and otherwise good; only its length is wrong."},
        {"name": "file-changed", "frames": [header["jws"], {"binary": chunks[0]}, {"binary": b64u(bytes(bad))}], **lo,
         "held": "bob", "outcome": [{"refuse": "file"}], "note": "One bit of the second chunk flipped."},
        {"name": "file-with-key", "frames": [keyed["jws"]] + [{"binary": c} for c in chunks], **lo, "held": "bob",
         "outcome": [{"refuse": "file"}, {"refuse": "file"}, {"refuse": "file"}],
         "note": "A file header with a key, as the inbox would carry it; on the channel a file has none. "
                 "Its chunks then come with no file expected."},
    ]
    return {"label": "htidp", "caps": {"frame": CALL_CAPS["frame"], "chunk": step, "file": CALL_CAPS["channel-file"]},
            "held": {"alice": alice_2["jws"], "bob": bob_1["jws"], "carol": carol_10["jws"]},
            "file-bytes": b64u(CHANNEL_FILE), "cases": frames}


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
    write("call.json", call_vectors())
    write("call-refused.json", call_refused())
    write("data.json", data_vectors())


if __name__ == "__main__":
    main()
