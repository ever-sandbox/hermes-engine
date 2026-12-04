"""A liberação da quarentena retoma só o target liberado, não o resto que espera no ambiente."""

from typing import Any

import pytest

from hermes.domain.promotion import EnvSpec
from hermes.services import released
from hermes.services.candidate import ReleaseContext

ENVS = [
    EnvSpec("dev", None, True, False, ()),
    EnvSpec("homolog", "dev", False, False, ()),
    EnvSpec("prod", "homolog", False, True, ()),
]
RELEASE = """ambiente: {env}
alvo: loja
digest: sha256:{digest}
rollback: {commit}
motivo: a falha era do banco, não da imagem
"""


class _Tree:
    def __init__(self, env: str) -> None:
        self.text = RELEASE.format(env=env, digest="1" * 64, commit="a" * 40)

    def read(self, path: str) -> str | None:
        return self.text if path.startswith(".hermes/quarentena/") else None

    def list_files(self) -> tuple[str, ...]:
        return ()


@pytest.mark.parametrize(("env", "opener"), [("homolog", "open_promotion"), ("prod", "open_candidate")])
def test_only_the_released_target_is_resumed(
    env: str, opener: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[ReleaseContext] = []

    def opened(_prs: Any, _tree: Any, ctx: ReleaseContext, *_: Any) -> list[str]:
        seen.append(ctx)
        return ["aberto"]

    monkeypatch.setattr(released, opener, opened)
    ctx = ReleaseContext("a" * 40, "main")
    lines = released.resume_released(
        None,  # type: ignore[arg-type]
        _Tree(env),  # type: ignore[arg-type]
        ctx,
        ENVS,
        [".hermes/quarentena/x.yml"],
    )
    assert lines[-1] == "aberto"
    assert [c.targets for c in seen] == [("loja",)]
