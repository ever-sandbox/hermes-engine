"""Cálculos DORA (ADR 0035): puros, com números fáceis de conferir à mão."""

from hermes.domain.dora import (
    Change,
    Deploy,
    DeployKind,
    Stats,
    failure_rate,
    green_share,
    restore_times,
    stats,
    would_block,
)
from hermes.domain.trunk import TrunkPolicy

H = 3600
D = DeployKind.DELIVERY


def test_stats_nearest_rank() -> None:
    assert stats([]) == Stats(None, None, 0)
    assert stats([5.0]) == Stats(5.0, 5.0, 1)
    assert stats(float(x) for x in range(1, 11)) == Stats(5.0, 9.0, 10)


def test_failure_rate_and_restore_per_environment() -> None:
    deploys = [
        Deploy("a", 0, D, "prod"),
        Deploy("b", 1 * H, D, "prod-eu"),
        Deploy("c", 3 * H, DeployKind.ROLLBACK, "prod"),
        Deploy("d", 4 * H, D, "prod"),
        Deploy("e", 6 * H, DeployKind.HOTFIX, "prod"),
        Deploy("f", 7 * H, DeployKind.ROLLBACK, "prod-x"),  # sem entrega antes: fora do MTTR
    ]
    assert failure_rate(deploys) == (3, 3)
    assert restore_times(deploys) == [3.0, 2.0]


def test_green_share_ignores_undecided_time() -> None:
    points = [(0, "success"), (10, "failure"), (15, "pending"), (20, "success")]
    assert green_share(points, 40) == 85.7  # verde 10 + 20, vermelho 5; pendente fora
    assert green_share([(0, None)], 10) is None


def test_would_block_uses_the_limits_in_block_mode() -> None:
    change = Change(1, "c", "feat: x", merged=10 * 86_400, lines=500, started=0, main_red=True)
    assert would_block(change, TrunkPolicy()) == {"TBD001", "TBD002", "TBD003"}
    fix = Change(2, "c", "fix: x", merged=0, lines=10, main_red=True)
    assert would_block(fix, TrunkPolicy()) == frozenset()
