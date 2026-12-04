"""O ciclo completo de uma entrega, passo a passo, com todas as execuções guardadas."""

from dataclasses import dataclass, field

from tests.e2e.lab.example import API, WEB, code
from tests.e2e.lab.workflow import Run
from tests.e2e.lab.world import World


@dataclass
class Cycle:
    """O mundo no fim do ciclo e o que cada etapa fez."""

    world: World
    runs: dict[str, Run] = field(default_factory=dict)
    built: dict[str, str] = field(default_factory=dict)
    """Target -> digest construído pelo push."""
    commit: str = ""

    def step(self, name: str, run: Run) -> Run:
        self.runs[name] = run
        return run

    def passed(self, name: str, run: Run) -> Run:
        assert run.ok, f"{name}\n{run.log()}"
        return self.step(name, run)

    def promote(self, env: str) -> None:
        """PR de promoção aberto -> CI -> fila -> push."""
        number = self.world.number(f"hermes/promover-{env}-")
        self.passed(f"pr {env}", self.world.ci(number))
        self.passed(f"push {env}", self.world.push(self.world.enter(number)))


def first_delivery(world: World) -> Cycle:
    """PR -> fila -> main -> dev -> homolog -> candidata -> aceite -> produção."""
    done = Cycle(world)
    files = {**code(API, "v1"), **code(WEB, "v1")}
    number = world.change("feat/loja", "feat: primeira versão da loja", files)
    done.passed("pr código", world.ci(number, "opened"))
    done.commit = world.enter(number)
    run = done.passed("push código", world.push(done.commit))
    done.built = {a["target"]: a["digest"] for a in world.report(run)["artifacts"]}
    done.promote("dev")
    done.promote("homolog")

    candidate = world.number("hermes/candidata-prod-")
    done.step("candidata sem aceite", world.ci(candidate, "opened"))
    world.hub.review(candidate, "caio")
    done.passed("candidata aceita", world.ci(candidate))
    done.passed("push candidata", world.push(world.enter(candidate)))

    production = world.number("hermes/promover-prod-")
    done.step("produção sem aprovação", world.ci(production, "opened"))
    world.hub.review(production, "bia")
    done.passed("produção aprovada", world.ci(production))
    done.passed("push produção", world.push(world.enter(production)))
    return done
