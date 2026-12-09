"""Arquivos de cada stack do ``hermes novo``: app mínimo, teste e Dockerfile por target.

Os templates ficam em ``templates/stacks/<stack>/``. O app de cada stack responde ``GET /health``
com ``{"status":"ok"}`` (probe do Kubernetes e smoke do Hermes), roda como usuário não root e usa
imagens base com tag fixa. A ideia é o mínimo que builda e passa nos gates do Hermes; o time
troca o conteúdo pelo produto de verdade.
"""

from collections.abc import Callable, Mapping

from hermes.adapters.worktree import read_template
from hermes.contracts.new_repo import NewRepoSpec
from hermes.domain.new_repo import PlannedTarget, java_package, pascal, stable_guid
from hermes.domain.targets import Stack
from hermes.services.scaffold import fill_template

__all__ = ["dotnet_namespace", "stack_files"]

Files = dict[str, str]


def _render(target: PlannedTarget, mapping: Mapping[str, str], values: Mapping[str, str]) -> Files:
    """Caminho no target → template; todos com os mesmos valores."""
    return {
        target.file(path): fill_template(read_template(template), values)
        for path, template in mapping.items()
    }


def _common(target: PlannedTarget) -> dict[str, str]:
    return {"ALVO": target.id, "PORTA": str(target.porta), "DIR": target.dir}


def dotnet_namespace(spec: NewRepoSpec, target: PlannedTarget) -> str:
    """``<Produto>.<Target>`` no monorepo; ``<Produto>`` no single repo."""
    produto = pascal(spec.produto)
    return produto if not target.path else f"{produto}.{pascal(target.id)}"


def _dotnet(spec: NewRepoSpec, target: PlannedTarget) -> Files:
    ns = dotnet_namespace(spec, target)
    solution = f"{spec.produto if not target.path else target.id}.sln"
    values = {
        **_common(target),
        "NS": ns,
        "GUID_API": stable_guid(spec.nome, target.id, "api"),
        "GUID_TESTES": stable_guid(spec.nome, target.id, "testes"),
    }
    base = "stacks/dotnet"
    return _render(
        target,
        {
            solution: f"{base}/solution.sln.tmpl",
            "Dockerfile": f"{base}/Dockerfile.tmpl",
            f"src/{ns}.Api/{ns}.Api.csproj": f"{base}/Api.csproj.tmpl",
            f"src/{ns}.Api/Program.cs": f"{base}/Program.cs.tmpl",
            f"src/{ns}.Api/Saudacao.cs": f"{base}/Saudacao.cs.tmpl",
            f"src/{ns}.Api/Saude.cs": f"{base}/Saude.cs.tmpl",
            f"tests/{ns}.UnitTests/{ns}.UnitTests.csproj": f"{base}/UnitTests.csproj.tmpl",
            f"tests/{ns}.UnitTests/SaudacaoTests.cs": f"{base}/SaudacaoTests.cs.tmpl",
        },
        values,
    )


def java_package_of(spec: NewRepoSpec, target: PlannedTarget) -> str:
    """Pacote Java do target: ``<produto>.<target>`` (no single, só o produto)."""
    names = (spec.produto,) if not target.path else (spec.produto, target.id)
    return java_package(*names)


def _java(spec: NewRepoSpec, target: PlannedTarget) -> Files:
    package = java_package_of(spec, target)
    values = {**_common(target), "PACOTE": package, "GRUPO": java_package(spec.produto)}
    folder = package.replace(".", "/")
    base = "stacks/java"
    return _render(
        target,
        {
            "pom.xml": f"{base}/pom.xml.tmpl",
            "Dockerfile": f"{base}/Dockerfile.tmpl",
            f"src/main/java/{folder}/App.java": f"{base}/App.java.tmpl",
            "src/main/resources/application.properties": f"{base}/application.properties.tmpl",
            f"src/test/java/{folder}/AppTest.java": f"{base}/AppTest.java.tmpl",
        },
        values,
    )


def _angular(spec: NewRepoSpec, target: PlannedTarget) -> Files:
    base = "stacks/angular"
    return _render(
        target,
        {
            "package.json": f"{base}/package.json.tmpl",
            "package-lock.json": f"{base}/package-lock.json.tmpl",
            "angular.json": f"{base}/angular.json.tmpl",
            "tsconfig.json": f"{base}/tsconfig.json.tmpl",
            "tsconfig.app.json": f"{base}/tsconfig.app.json.tmpl",
            "Dockerfile": f"{base}/Dockerfile.tmpl",
            "docker/nginx.conf": f"{base}/nginx.conf.tmpl",
            "src/index.html": f"{base}/index.html.tmpl",
            "src/main.ts": f"{base}/main.ts.tmpl",
            "src/styles.scss": f"{base}/styles.scss.tmpl",
            "src/app/core/app.component.ts": f"{base}/app.component.ts.tmpl",
            "src/app/shared/saudacao.ts": f"{base}/saudacao.ts.tmpl",
            "src/app/shared/saudacao.spec.ts": f"{base}/saudacao.spec.ts.tmpl",
        },
        _common(target),
    )


_BUILDERS: Mapping[Stack, Callable[[NewRepoSpec, PlannedTarget], Files]] = {
    Stack.DOTNET: _dotnet,
    Stack.JAVA: _java,
    Stack.ANGULAR: _angular,
}


def stack_files(spec: NewRepoSpec, target: PlannedTarget) -> Files:
    """Arquivos do target: os da stack, o ``.dockerignore`` e, no single, nada além."""
    files = _BUILDERS[target.stack](spec, target)
    files[target.file(".dockerignore")] = read_template("novo/dockerignore.tmpl")
    return files
