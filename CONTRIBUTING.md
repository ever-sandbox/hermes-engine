# Contribuindo com o hermes-engine

Este código é feito para **pessoas darem suporte**. Toda regra abaixo existe porque a falta
dela já causou dor: arquivos de milhares de linhas, a mesma regra implementada em vários
lugares, lógica escondida em YAML, gates que passavam calados.

## Preparar o ambiente

```bash
uv sync                      # Python 3.12 + dependências
uv run pytest -n auto        # testes em paralelo (um processo por CPU)
```

Rodar o self-CI inteiro localmente (é o mesmo que o CI roda):

```bash
uv run ruff format --check . && uv run ruff check .
uv run mypy
uv run lint-imports
uv run pytest -n auto && uv run hermes-schemas check   # rápido: -m "not e2e and not lento"
uv run python -m tools.guards size
uv run python -m tools.guards workflows
uv run python -m tools.guards literals
uv run python -m tools.guards changelog
```

O E2E (Dagger, registry, git e cosign de verdade) é **portão da tag, não do PR**: no PR ele só
roda com a etiqueta `e2e` ou se você muda um workflow reutilizável (`ci`, `promote`, `rollback`,
`quebra-vidro`) ou `images/`. Antes de criar a tag de uma versão, dispare-o na `main` e espere
verde; a Release não sai sem isso. Veja [docs/referencia/e2e.md](docs/referencia/e2e.md).

```bash
uv run --group e2e pytest -m e2e tests/e2e
```

## Regras de código (verificadas no CI)

| Regra | Limite | Quem verifica |
|---|---|---|
| Camadas `entrypoints → services → adapters → contracts → domain` | só nessa direção | `lint-imports` |
| `domain/` é puro | sem IO, pydantic, YAML, Dagger, `os`, `pathlib` | `lint-imports` |
| Tamanho de arquivo `.py` | aviso > 300, falha > 500 linhas | `guards size` |
| Complexidade por função | ≤ 10 (C901), ≤ 40 statements, ≤ 10 branches | `ruff` |
| Tipos | `mypy --strict` | `mypy` |
| Processos externos | só em `hermes.adapters` | `ruff` (banned-api) |
| Import dinâmico | proibido | `ruff` (banned-api) |
| `run:` de workflow | uma única chamada, sem `&&`, `\|`, `;`, `if`, multilinha | `guards workflows` |
| `uses:` de action externa | SHA completo de commit + `# vX.Y.Z` (versão que roda em Node 24) | `guards workflows` |
| Nomes de org/empresa | nunca no repo (repo é público) | `guards literals` |
| Schemas publicados | sempre iguais aos modelos | `hermes-schemas check` |
| Versão nova no `pyproject.toml` | tem a seção `## vX.Y.Z` no `CHANGELOG.md` | `guards changelog` |

### Como escrever

- **Uma responsabilidade por módulo.** Sem mixins, sem classe "Core" que faz tudo.
- **Valores do domínio** são `@dataclass(frozen=True)`; **pydantic só na fronteira**
  (`contracts/`).
- **Sem estado global.** Dependências entram como parâmetro.
- **Erros dizem o que, onde e como corrigir.** Achados têm `rule_id` no formato `ABC123`.
- **Uma fonte de verdade por regra.** Se uma regra aparece em dois lugares, um deles está errado.
- **Idioma:** identificadores em inglês; docstrings, mensagens ao dev e docs em pt-BR.

### Códigos de saída (todo comando)

| Código | Significado |
|---|---|
| 0 | passou |
| 1 | um check falhou |
| 2 | config inválida |
| 3 | bloqueado por política |
| 4 | erro de infraestrutura |

Com vários achados vale a precedência 4 > 2 > 3 > 1.

## Dados sensíveis

Este repositório é **público**. Nunca versione nome de empresa, org interna, cluster, produto,
time, host, App ID ou credencial. Os exemplos usam a org fictícia `acme`.

O guard `literals` procura termos proibidos que **não ficam no repo**:

- no CI, vêm do secret `HERMES_FORBIDDEN_LITERALS`;
- localmente, vêm do arquivo `.hermes-forbidden` (ignorado pelo git), com um termo por linha.

## Mudando um contrato

1. Altere o modelo em `src/hermes/contracts/`.
2. Rode `uv run hermes-schemas export`.
3. Atualize `examples/` e os testes.
4. Mudança incompatível exige nova versão do contrato e um ADR.

## Commits e PRs

- Conventional Commits (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `ci:`, `chore:`).
- PRs pequenos, squash merge, com o check `Hermes CI` verde.
- Mudança que o dev do time percebe entra no [`CHANGELOG.md`](CHANGELOG.md), em "Em desenvolvimento":
  o que muda para ele, se precisa fazer algo e o que foi corrigido. No PR da versão, a seção vira
  `## vX.Y.Z (dd/mm/aaaa)`; a tag publica a Release com esse texto (workflow `release`).
- Decisões de arquitetura viram ADR em `docs/adr/` (contexto, decisão, consequências).
- Backlog no GitHub Issues/Projects, não em arquivos `.md` de estado.
