# 0009 — IDs e descoberta de targets pelo padrão de monorepo

**Contexto.** O padrão de monorepo de produto define o target direto em
`apps/<categoria>/<target>/` e o subtarget em `apps/<categoria>/<bc>/<sub>/`, com ID global
`<bc>-<sub>`. No .NET, a `.sln` fica na raiz do target, com vários `.csproj` em `src/` e
`tests/`. O ID antigo (o caminho inteiro com `-`) e a regra "cada `.csproj` é um target"
contrariavam o padrão.

**Decisão.**
- O ID segue o padrão: `<target>`, `<bc>-<sub>` e `<lib>` para `shared/libraries/`.
- A `.sln` define o target .NET, e as dependências vêm de todos os `.csproj` dele.
- Uma mudança na raiz do bounded context seleciona todos os seus subtargets.
- `observability/` é inerte.
- IDs duplicados são erro. O `doctor` avisa sobre targets fora das pastas do padrão.

**Consequências.** É uma mudança incompatível nos IDs (v0.7.0): imagens e overlays passam a
usar o ID novo. Repos fora do padrão continuam funcionando com o ID de compatibilidade.
