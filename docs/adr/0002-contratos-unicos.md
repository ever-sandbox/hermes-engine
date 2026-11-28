# 0002 — Contratos únicos gerados dos modelos

**Contexto.** Vários formatos incompatíveis de config para o mesmo propósito, e parsers
paralelos (inclusive `grep` em YAML), fazem as superfícies divergirem.

**Decisão.** Um contrato por propósito: `hermes.yml` v2, `hermes-org.yml`, `waivers.yml` e
`hermes-report.json`. Os modelos pydantic em `contracts/` são a fonte; os JSON Schemas são
gerados e conferidos no CI. O `hermes-report.json` alimenta o resumo do job, o comentário do
PR, o portal e o CLI.

**Consequências.** Mudança de contrato passa por um só lugar. Mudança incompatível exige nova
versão e um ADR.
