# 0008 — Modo desenvolvimento (autoaprovação temporária)

**Contexto.** Para validar a plataforma com uma única pessoa, a regra de produção ("aprovação
de alguém que não é o autor") bloqueia tudo. O GitHub também não deixa o autor aprovar o
próprio PR.

**Decisão.** `governanca.modo_dev` no `hermes-org.yml` (nunca no repo), com `expira`
obrigatória de no máximo 90 dias e um `motivo`. Enquanto estiver ativo:
- a etiqueta `hermes:aprovado`, colocada por um aprovador (inclusive o autor), conta como
  aprovação de produção;
- toda execução mostra o aviso `DEV001`.

Fora do modo, a etiqueta é ignorada. Depois da expiração o modo é ignorado sozinho (`DEV002`).
O CI passa a ler o `hermes-org.yml` do repo `.github` da org.

**Consequências.** Dá para validar o ciclo inteiro sozinho, de forma visível e com prazo. Antes
de uso real, o modo precisa ser removido. O caller precisa escutar `pull_request: labeled`.
