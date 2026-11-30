"""harness/keys.py against spec/vectors/, with no host: what the suite makes is what the spec says.

The keyed tests trust this library to make key sets, vouches and signatures the way a client
and a host would. If it drifts from the vectors, they would test the wrong thing.
"""

from __future__ import annotations

import hashlib
import json

from harness import keys as K
from harness.spec import REPO, check

VECTORS = REPO / "spec" / "vectors"


def load(name: str) -> dict:
    return json.loads((VECTORS / name).read_text(encoding="utf-8"))


def vector_seed(label: str) -> bytes:
    return hashlib.sha256(("htidp vector: " + label).encode()).digest()


def test_root_from_entropy():
    for case in load("phrase.json")["cases"]:
        p = K.Person(bytes.fromhex(case["entropy"]))
        assert p.root.seed.hex() == case["root-seed"], case["name"]
        assert p.kid == case["kid"], case["name"]
        assert p.phrase == case["phrase"], case["name"]


def _device(inputs: dict, entry: dict) -> K.Device:
    return K.Device(entry["name"], K.Key(bytes.fromhex(inputs["sign-seed"])), bytes.fromhex(inputs["seal-private"]),
                    entry["added"])


def test_key_set_matches_the_vector():
    v = load("key-set.json")
    first = next(c for c in v["cases"] if json.loads(c["payload"])["seq"] == 1
                 and json.loads(c["payload"])["root"] == K.Key(bytes.fromhex(v["inputs"]["alice-root-seed"])).b64u)
    payload = json.loads(first["payload"])
    alice = K.Key(bytes.fromhex(v["inputs"]["alice-root-seed"]))
    assert K.jws(alice, first["payload"].encode("utf-8")) == first["jws"]
    devices = v["inputs"]["devices"]
    made = [_device(devices[n], e).entry() for n, e in zip(("phone", "laptop"), payload["devices"])]
    assert made == payload["devices"]
    host = K.Key(bytes.fromhex(v["inputs"]["host-key-seed"]))
    entry = K.host_entry(host.b64u, until=payload["hosts"][0]["until"])
    assert entry == payload["hosts"][0]
    check.read_key_set(first["jws"])  # and the spec's reader takes it


def test_person_key_set_reads():
    p = K.Person()
    host = K.Key(b"\x07" * 32)
    token = p.key_set(1, [K.host_entry(host.b64u)])
    got = check.read_key_set(token)
    assert got["root"] == p.root.b64u and got["seq"] == 1


def test_signed_request_matches_the_vector():
    hosts = load("key-set.json")["inputs"]
    seeds = [bytes.fromhex(hosts["host-key-seed"]), bytes.fromhex(hosts["bob-host-key-seed"])]
    for case in load("signed-request.json")["cases"]:
        key = next(K.Key(s) for s in seeds if K.Key(s).kid == case["keyid"])
        h = K.sign_request(key, case["method"], case["target-uri"], case["body"].encode("utf-8"), case["created"])
        for name, value in h.items():
            assert case["headers"][name] == value, (case["name"], name)


def test_signed_response_matches_the_vector():
    for case in load("signed-response.json")["cases"]:
        headers = {k.lower(): v for k, v in case["headers"].items()}
        key = K.unb64u(case["key"])
        body = case["body"].encode("utf-8")
        ok = K.response_verifies(headers, case["status"], body, case["request-target-uri"], key)
        assert ok, case["name"]
        assert not K.response_verifies(headers, case["status"] + 1, body, case["request-target-uri"], key)


def test_vouch_matches_the_vector():
    v = load("vouch.json")
    ks = load("key-set.json")["inputs"]
    acme = K.Key(bytes.fromhex(v["inputs"]["acme-root-seed"]))
    bob = K.Key(bytes.fromhex(ks["bob-root-seed"]))
    one = next(c for c in v["cases"] if c["name"] == "chain-of-1")
    want = one["chain"][0]
    p = K.payload_of(want)
    issuer = K.Person.__new__(K.Person)
    issuer.root, issuer.kid = acme, acme.kid
    made = issuer.vouch(bob.public, org=p["org"], role=p["role"], may_vouch=p["may-vouch"], until=p["until"],
                        issued=p["issued"], vid=K.b64u(vector_seed("vouch id acme bob"))[:22])
    assert made == want


def test_safety_number_matches_the_vector():
    for case in load("safety-number.json")["cases"]:
        assert K.safety_number(K.unb64u(case["a"]), K.unb64u(case["b"])) == case["shown"], case["name"]
