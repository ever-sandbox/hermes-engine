"""Laboratório e mundos dos cenários (``pytest -m e2e``)."""

import os
import re
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from tests.e2e.lab import images
from tests.e2e.lab.containers import Lab
from tests.e2e.lab.cycle import Cycle, first_delivery
from tests.e2e.lab.hub import Hub
from tests.e2e.lab.pki import Authority
from tests.e2e.lab.server import Gateway
from tests.e2e.lab.world import World, clone_world, drop

_BASE = "base"


def _out(tmp: pytest.TempPathFactory) -> Path:
    """Onde ficam os logs: ``E2E_LOGS`` (o CI publica) ou a pasta temporária."""
    wanted = os.environ.get("E2E_LOGS")
    return Path(wanted).resolve() if wanted else tmp.mktemp("logs")


@pytest.fixture(scope="session")
def lab(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Lab]:
    found = Lab(tmp_path_factory.mktemp("lab"))
    try:
        found.start()
        yield found
    finally:
        found.stop()


@pytest.fixture(scope="session")
def authority(lab: Lab) -> Authority:
    found = Authority(lab.root / "pki").create()
    images.publish(lab, found)
    return found


@pytest.fixture(scope="session")
def gateway(authority: Authority) -> Iterator[Gateway]:
    found = Gateway(authority)
    found.start()
    yield found
    found.stop()


@pytest.fixture(scope="session")
def logs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _out(tmp_path_factory)


@pytest.fixture(scope="session")
def new_world(
    lab: Lab, authority: Authority, gateway: Gateway, logs: Path
) -> Callable[[str, bool], World]:
    """Org e repositório novos, sem nenhuma entrega, com o registry vazio."""
    lab.snapshot("vazio")

    def make(name: str, lines: bool) -> World:
        lab.restore("vazio")
        folder = logs / name
        world = World(lab, Hub(folder / "hub"), gateway, authority, folder / "runs")
        return world.found(lines)

    return make


@pytest.fixture(scope="session")
def cycle(new_world: Callable[[str, bool], World], lab: Lab) -> Iterator[Cycle]:
    """O ciclo completo, uma vez, com CI de verdade em cada etapa."""
    done = first_delivery(new_world("ciclo", True))
    lab.snapshot(_BASE)
    yield done
    drop(done.world)


@pytest.fixture
def world(cycle: Cycle, logs: Path, request: pytest.FixtureRequest) -> Iterator[World]:
    """Cópia do mundo com a v1 dos dois targets em produção."""
    # O Dagger não monta pasta cujo caminho tenha colchetes (os do ID do pytest).
    folder = logs / re.sub(r"\W+", "-", request.node.name).strip("-")
    found = clone_world(cycle.world, folder, _BASE)
    found.gateway.refused.clear()
    yield found
    problems = [*found.api.unknown, *found.api.denied, *found.gateway.leaks()]
    drop(found)
    assert not problems, problems
