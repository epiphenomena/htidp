"""The keys module against spec/vectors: key sets, seq outcomes, signed requests and responses,
safety numbers and vouch shapes."""

import base64
import json
from pathlib import Path

import pytest

from htidp_host import keys

VECTORS = Path(__file__).resolve().parents[3] / "spec" / "vectors"


def load(name):
    return json.loads((VECTORS / name).read_text())


def cases(name):
    return [pytest.param(c, id=c["name"]) for c in load(name)["cases"]]


@pytest.mark.parametrize("case", cases("key-set.json"))
def test_key_set_read(case):
    ks = keys.read_key_set(case["jws"])
    assert ks.payload == json.loads(case["payload"])
    assert ks.root_kid == json.loads(case["header"])["kid"]


@pytest.mark.parametrize("case", cases("key-set-refused.json"))
def test_key_set_refused(case):
    with pytest.raises(keys.Refused) as got:
        keys.read_key_set(case["jws"])
    assert got.value.reason == case["reason"]


@pytest.mark.parametrize("case", cases("seq.json"))
def test_seq(case):
    held = keys.read_key_set(case["held"]) if case["held"] else None
    want = {"higher": "accept"}.get(case["outcome"], case["outcome"])
    assert keys.seq_outcome(held, keys.read_key_set(case["offered"])) == want


@pytest.mark.parametrize("case", cases("signed-request.json"))
def test_signed_request(case):
    body = case["body"].encode()
    seed = bytes.fromhex(load("key-set.json")["inputs"]["bob-host-key-seed"])
    assert keys.b64u(keys.public_of(seed)) == case["key"]
    base, _ = keys.request_base(case["method"], case["target-uri"], body, case["created"], case["keyid"])
    assert base.decode() == case["signature-base"]
    headers = keys.sign_request(seed, case["keyid"], case["method"], case["target-uri"], body, case["created"])
    want = {k: v for k, v in case["headers"].items() if k.lower() != "content-type"}
    assert headers == want
    sig = base64.b64decode(headers["Signature"][len("htidp=:"):-1])
    assert keys.b64u(sig) == case["signature-b64url"]

    # The receiver's check, with a key set that lists this host key for peer-requests.
    ks = keys.KeySet("", {"root": "", "seq": 1, "hosts": [
        {"kid": case["keyid"], "key": keys.b64u(keys.public_of(seed)), "may": ["peer-requests"],
         "until": "2099-01-01T00:00:00Z"}]})
    lower = {k.lower(): v for k, v in headers.items()}
    assert keys.check_request(lower, case["method"], case["target-uri"], body or b"", case["created"], ks) is None
    assert keys.check_request(lower, case["method"], case["target-uri"] + "x", body or b"", case["created"], ks) == "signature"
    assert keys.check_request(lower, case["method"], case["target-uri"], body or b"", case["created"] + 301, ks) == "created"
    assert keys.check_request({}, case["method"], case["target-uri"], body or b"", case["created"], ks) == "no signature"


@pytest.mark.parametrize("case", cases("signed-response.json"))
def test_signed_response(case):
    body = case["body"].encode()
    base, _ = keys.response_base(case["status"], body, case["request-target-uri"], case["created"], case["keyid"])
    assert base.decode() == case["signature-base"]
    seed = bytes.fromhex(load("key-set.json")["inputs"]["host-key-seed"])
    assert keys.b64u(keys.public_of(seed)) == case["key"]
    headers = keys.sign_response(seed, case["keyid"], case["status"], body, case["request-target-uri"], case["created"])
    want = {k: v for k, v in case["headers"].items() if k.lower() != "content-type"}
    assert headers == want
    ks = keys.KeySet("", {"root": "", "seq": 1, "hosts": [
        {"kid": case["keyid"], "key": case["key"], "may": ["card"], "until": "2099-01-01T00:00:00Z"}]})
    lower = {k.lower(): v for k, v in headers.items()}
    assert keys.check_response(lower, case["status"], body, case["request-target-uri"], ks, 0)
    assert not keys.check_response(lower, case["status"], body + b" ", case["request-target-uri"], ks, 0)


@pytest.mark.parametrize("case", cases("safety-number.json"))
def test_safety_number(case):
    assert keys.safety_number(keys.unb64u(case["a"]), keys.unb64u(case["b"])) == case["shown"]
    assert keys.safety_number(keys.unb64u(case["b"]), keys.unb64u(case["a"])) == case["shown"]


@pytest.mark.parametrize("case", cases("vouch.json"))
def test_vouch_shape(case):
    got = keys.vouch_shape(case["chain"], case["root"])
    assert got == {k: case["outcome"][k] for k in ("org", "role", "until")}


HOST_REASONS = {"too-long", "payload", "kid", "chain", "subject"}


@pytest.mark.parametrize("case", cases("vouch-refused.json"))
def test_vouch_refused(case):
    """A host checks the shape only; refusals that need the org file or the clock pass it."""
    if case["reason"] in HOST_REASONS:
        with pytest.raises(keys.Refused) as got:
            keys.vouch_shape(case["chain"], case["root"])
        assert got.value.reason == case["reason"]
    else:
        keys.vouch_shape(case["chain"], case["root"])
