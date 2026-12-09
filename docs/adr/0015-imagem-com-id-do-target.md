# 0015 — Imagem com o ID do target

> **Substituída em parte pela [ADR 0039](0039-imagem-por-repositorio.md)** (v0.44.0): a imagem é
> `<registry>/<repositório>/<target>` e o ID só precisa ser único no repositório.

**Contexto.** O padrão de monorepo pede o mesmo ID do target no diretório, na imagem, nos
recursos K8s, no catálogo e nos checks. O engine publicava `<registry>/<produto>-<alvo>`
(`loja-loja-api`), o que obrigava a explicar a diferença em cada lugar.

**Decisão.**
- A imagem passa a ser `<registry>/<alvo>` (`ghcr.io/<org>/loja-api`). O `hermes init` gera a
  base do Kustomize com esse nome.
- **Transição.** A promoção substitui no overlay a entrada antiga do mesmo alvo: mesmo nome, ou
  último segmento igual a `<alvo>` ou terminado em `-<alvo>`. O rollback volta o digest com o
  nome de imagem que ele tinha na época.

**Consequências.**
- O ID do target é global na org. Dois produtos no mesmo registry não podem ter um target com o
  mesmo ID. O padrão já exige ID único, e o registry da org pode ganhar um prefixo de produto
  (`registry: ghcr.io/<org>/<produto>`) se for preciso separar.
- A base do Kustomize dos repos existentes precisa apontar para o nome novo, senão o overlay não
  troca a imagem. O CFG010 não pega esse caso, porque o overlay continua renderizando.
