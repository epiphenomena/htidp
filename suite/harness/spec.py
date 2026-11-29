"""spec/check.py, imported from its path: the HTML reader, the vCard reader, the schemas.

check.py reports by appending to its module-level `failures` list. The functions here clear the
list, call it, and hand back what it found, so a test can assert on it.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SPEC = REPO / "spec"


def _load():
    spec = importlib.util.spec_from_file_location("spec_check", SPEC / "check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = _load()
SCHEMAS, REGISTRY = check.load_schemas()
assert not check.failures, check.failures


def _collect(fn, *args) -> list[str]:
    check.failures.clear()
    fn(*args)
    found = list(check.failures)
    check.failures.clear()
    return found


def schema_errors(where: str, data, name: str | None = None) -> list[str]:
    """What is wrong with data under schemas/<name>.json (by default, its `type`)."""
    if name is None:
        name = data.get("type") if isinstance(data, dict) else None
    if name not in SCHEMAS:
        return [f"{where}: no schema for type {name!r}"]
    return _collect(check.validate, where, data, SCHEMAS[name], REGISTRY)


def compare_errors(where: str, page: dict, data: dict) -> list[str]:
    """Where the resource read out of a page and its JSON form disagree (00, section 4)."""
    return _collect(check.compare, where, page, data)


def vcard_errors(where: str, raw: bytes, data: dict) -> list[str]:
    """Where a vCard and the mapping of 11 section 7 applied to data['card'] disagree."""
    return _collect(check.check_vcf, where, raw, data)


def read_html(text: str) -> dict:
    return check.read_html(text)


def without_current(resource):
    return check.without_current(resource)


def digest(url: str) -> str:
    """The peer digest of 10 section 4.2."""
    raw = hashlib.sha256(url.encode("utf-8")).digest()
    return "sha256:" + base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


assert digest("https://b.example/c/Xh5cN1tGy8Wq3ZfB7mKa2Q") == "sha256:ZYI8sYxqDcggYR1-O6cTO82vAL7acHSRD2rWaG8mpok"
