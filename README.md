# hermes-engine

Motor de CI/CD do Hermes. O orquestrador (GitHub Actions) só dispara; toda a lógica mora aqui,
testável e reproduzível localmente.

| O que | Onde |
|---|---|
| Contratos (fonte de verdade) | `src/hermes/contracts/` → `schemas/*.schema.json` |
| Regras puras (níveis, gates, política "só endurece") | `src/hermes/domain/` |
| Exemplos | `examples/` |
| Como contribuir e regras de código | [CONTRIBUTING.md](CONTRIBUTING.md) |
| Arquitetura | [docs/arquitetura.md](docs/arquitetura.md) |
| Decisões | [docs/adr/](docs/adr/) |

## Uso rápido

```bash
uv sync
uv run hermes-schemas validate hermes.yml repo     # valida o hermes.yml do seu repo
uv run hermes-schemas check                         # schemas publicados estão em dia?
```

Estado: **fase 1** (contratos e self-CI). CLI completo, execução com Dagger e CD vêm nas
próximas fases.
