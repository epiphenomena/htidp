"""Fixtures: the hosts under test, the two runs, and a client per person per run.

Options:
  --hosts python,ts,go   every ordered pair of these is tested (default: python)
  --pair python:go       exactly this pair: Alice's host, then Bob's host
  --third go             the kind of the third host in the move test (default: Alice's)
"""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from harness import flows  # noqa: E402
from harness.client import RUNS, Checker, Client, Registry  # noqa: E402
from harness.fake import FakePeer  # noqa: E402
from harness.hosts import Host  # noqa: E402


def pytest_addoption(parser):
    g = parser.getgroup("htidp")
    g.addoption("--hosts", default="python", help="comma-separated host kinds (dirs under hosts/)")
    g.addoption("--pair", default=None, help="ALICE:BOB, e.g. python:go")
    g.addoption("--third", default=None, help="kind of the third host in the move test")


def pairs(config) -> list[tuple[str, str]]:
    if config.getoption("--pair"):
        a, b = config.getoption("--pair").split(":")
        return [(a, b)]
    kinds = [k.strip() for k in config.getoption("--hosts").split(",") if k.strip()]
    return list(itertools.product(kinds, kinds))


def pytest_generate_tests(metafunc):
    if "pair_kinds" in metafunc.fixturenames:
        ps = pairs(metafunc.config)
        metafunc.parametrize("pair_kinds", ps, ids=[f"{a}:{b}" for a, b in ps], scope="session")
    if "run" in metafunc.fixturenames:
        metafunc.parametrize("run", RUNS, scope="session")


def pytest_report_header(config):
    return f"htidp pairs: {', '.join(f'{a}:{b}' for a, b in pairs(config))}; runs: {', '.join(RUNS)}"


class Hosts:
    """Every host started in the session, so that all of them are stopped at the end."""

    def __init__(self, logdir: Path):
        self.logdir = logdir
        self.started: list[Host] = []

    def start(self, kind: str, label: str, dev: bool = True, env: dict | None = None) -> Host:
        h = Host(kind, label, dev=dev, logdir=self.logdir, env=env)
        self.started.append(h)
        return h.start()

    def stop_all(self):
        for h in self.started:
            h.stop()


def _sigterm(signum, frame):
    # pytest runs no teardown on SIGTERM; as an interrupt it does, and the hosts are stopped.
    raise KeyboardInterrupt(f"signal {signum}")


@pytest.fixture(scope="session")
def hosts(tmp_path_factory):
    import atexit
    import signal

    hs = Hosts(tmp_path_factory.mktemp("logs"))
    atexit.register(hs.stop_all)
    old = signal.signal(signal.SIGTERM, _sigterm)
    yield hs
    hs.stop_all()
    signal.signal(signal.SIGTERM, old)


@pytest.fixture(scope="module")
def pair_hosts(pair_kinds, run, hosts):
    """Fresh hosts for each test file and run. Owner pages list everything an account holds, so
    hosts kept for the whole session would make every page, and every test, slower than the last."""
    a_kind, b_kind = pair_kinds
    pair = hosts.start(a_kind, "A"), hosts.start(b_kind, "B")
    yield pair
    for h in pair:
        h.stop()


@pytest.fixture(scope="session")
def long_host(pair_kinds, hosts):
    """One host of Alice's kind for the whole session: the 60 s invites of the expiry tests are
    made in the first file and checked in the last."""
    return hosts.start(pair_kinds[0], "L")


@pytest.fixture
def long_alice(people, long_host, run) -> Client:
    return people.owner(long_host, "alice", run)


@pytest.fixture(scope="module")
def host_a(pair_hosts):
    return pair_hosts[0]


@pytest.fixture(scope="module")
def host_b(pair_hosts):
    return pair_hosts[1]


@pytest.fixture(scope="session")
def registry():
    return Registry()


@pytest.fixture(scope="session")
def checker(registry):
    return Checker(registry)


class People:
    """Clients made on demand, one per (host, account, run), kept for the session."""

    def __init__(self, checker):
        self.checker = checker
        self.made: dict = {}

    def owner(self, host: Host, account: str, run: str) -> Client:
        key = (host.base, account, run)
        if key not in self.made:
            self.made[key] = Client(run, self.checker, base=host.base, account=account,
                                    token=host.tokens[account])
        return self.made[key]

    def visitor(self, run: str) -> Client:
        key = ("visitor", run)
        if key not in self.made:
            self.made[key] = Client(run, self.checker)
        return self.made[key]

    def close(self):
        for c in self.made.values():
            c.close()


@pytest.fixture(scope="session")
def people(checker):
    p = People(checker)
    yield p
    p.close()


@pytest.fixture
def alice(people, host_a, run) -> Client:
    return people.owner(host_a, "alice", run)


@pytest.fixture
def bob(people, host_b, run) -> Client:
    return people.owner(host_b, "bob", run)


@pytest.fixture
def carol_a(people, host_a, run) -> Client:
    """Carol, a second account on Alice's host: for the rule that one account cannot see another's."""
    return people.owner(host_a, "carol", run)


@pytest.fixture
def visitor(people, run) -> Client:
    return people.visitor(run)


@pytest.fixture(scope="session")
def fake():
    f = FakePeer()
    yield f
    f.close()


@pytest.fixture
def pair(alice, bob, request) -> flows.Pair:
    """A fresh active connection between Alice and Bob, made in this run."""
    return flows.connect_pair(alice, bob, request.node.name)


# The 60-second invites are made by tests/test_aa_expiry_start.py, the first file to run, and
# checked by tests/test_zz_expiry.py, the last, so the suite does not sit waiting for them.
EXPIRING: dict = {}


@pytest.fixture(scope="session")
def expiring():
    return EXPIRING
