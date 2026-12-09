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
uv tool install git+https://github.com/<org>/hermes-engine@hermes/v0.5.0   # engine privado: antes, gh auth setup-git
hermes init --engine-repo <org>/hermes-engine   # prepara o repo (não sobrescreve nada)
hermes doctor                                   # o que falta?
hermes plan --base origin/main --why            # o que roda neste PR e por quê
```

Referência: [CLI](docs/referencia/cli.md) · [regras](docs/referencia/regras.md).

Estado: **fase 6** (CI com execução em contêiner e CD por PR de digest).
