# hermes-engine

Motor de CI/CD do Hermes. O orquestrador (GitHub Actions) só dispara e mostra; toda a lógica
mora aqui, em Python testável que roda igual no laptop e no CI.

| Quero... | Leia |
|---|---|
| Entender as camadas e os contratos | [Arquitetura](arquitetura.md) |
| Saber o que já está pronto do catálogo de pipelines | [Roadmap](roadmap.md) |
| Consultar comandos e flags do `hermes` | [Referência do CLI](referencia/cli.md) |
| Entender um achado (`CFG001`, `PRD001`...) | [Catálogo de regras](referencia/regras.md) |
| Saber por que algo é do jeito que é | [ADRs](adr/README.md) |

## Uso rápido

```bash
uv tool install git+https://github.com/<org>/hermes-engine@hermes/vX.Y.Z   # engine privado: antes, gh auth setup-git
hermes init --engine-repo <org>/hermes-engine   # prepara o repo (não sobrescreve nada)
hermes doctor                                   # o que falta?
hermes plan --base origin/main --why            # o que roda neste PR e por quê
```

## Fontes de verdade

- Contratos: modelos em `src/hermes/contracts/`, publicados como JSON Schema em `schemas/`.
- Regras puras (níveis, gates, política "só endurece", versão): `src/hermes/domain/`.
- Exemplos de configuração (org fictícia `acme`): `examples/`.
- Regras de código e como contribuir: `CONTRIBUTING.md`, na raiz do repositório.

A documentação de uso da plataforma inteira (tutorial do zero à produção, guias e explicações)
fica no repositório `hermes-docs`.
