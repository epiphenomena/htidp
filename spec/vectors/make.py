# /// script
# requires-python = ">=3.11"
# dependencies = ["cryptography>=44"]
# ///
"""Write the test vectors of 20-keys.md into spec/vectors/.

Run:  uv run --script spec/vectors/make.py

Every value comes from fixed inputs (seeds made from fixed labels, fixed times), so a second run
writes the same files byte for byte. Ed25519 signatures are deterministic, so they are exact.
spec/check.py reads these files and checks each value its own way; it does not import this.
"""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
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


if __name__ == "__main__":
    main()
