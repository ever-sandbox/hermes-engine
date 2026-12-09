"""Engine do Dagger externo: ``HERMES_DAGGER_HOST`` vira o ``_EXPERIMENTAL_DAGGER_RUNNER_HOST``."""

from hermes.adapters.containers import RUNNER_HOST_ENV, use_external_engine


def test_the_org_variable_points_the_cli_to_the_shared_engine() -> None:
    env = {"HERMES_DAGGER_HOST": " tcp://dagger-engine.dagger.svc:8080 "}
    use_external_engine(env)
    assert env[RUNNER_HOST_ENV] == "tcp://dagger-engine.dagger.svc:8080"


def test_without_the_variable_the_cli_starts_its_own_engine() -> None:
    env = {"HERMES_DAGGER_HOST": "", RUNNER_HOST_ENV: ""}
    use_external_engine(env)
    assert RUNNER_HOST_ENV not in env


def test_an_explicit_runner_host_wins() -> None:
    env = {"HERMES_DAGGER_HOST": "tcp://outro:8080", RUNNER_HOST_ENV: "kube-pod://dagger-0"}
    use_external_engine(env)
    assert env[RUNNER_HOST_ENV] == "kube-pod://dagger-0"
