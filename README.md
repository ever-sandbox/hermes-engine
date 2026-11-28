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
uv tool install git+https://github.com/<org>/hermes-engine@hermes/v0.3.0
hermes init --engine-repo <org>/hermes-engine   # prepara o repo (não sobrescreve nada)
hermes doctor                                   # o que falta?
hermes plan --base origin/main --why            # o que roda neste PR e por quê
```

Referência: [CLI](docs/referencia/cli.md) · [regras](docs/referencia/regras.md).

Estado: **fase 3** (CLI, `setup org` e workflow reutilizável `ci.yml` com o gate de
compliance). Execução de build/teste/scans com Dagger e CD vêm nas próximas fases.
