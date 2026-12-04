# 0010 — Smoke depois da promoção e rollback por PR

**Contexto.** O padrão de monorepo exige validar a inicialização do target e permitir voltar a
versão em minutos. Sem smoke, uma promoção quebrada seguia na cadeia.

**Decisão.**
- **Smoke.** `alvos.smoke.<target>` no `hermes.yml` define porta, caminho, texto esperado e,
  opcionalmente, a URL de cada ambiente. Quando uma promoção para um ambiente com
  `smoke: true` entra, o Hermes testa o health: na URL do ambiente, se houver; senão, subindo
  a imagem promovida (por digest) num contêiner.
- **Smoke falhou.** O Hermes abre um PR de rollback (digest anterior, tirado do histórico git do
  overlay) e não abre a promoção seguinte.
- **Merge de rollback.** Suspende a cadeia até o próximo build. É reconhecido pelo assunto do
  commit e, para commits de assunto desconhecido, pelo histórico do overlay (voltou a um digest
  já usado). Merge de PR de promoção do Hermes nunca é rollback, mesmo levando um digest antigo:
  com o cache de conteúdo (ADR 0014), um revert ou uma mudança fora do hash reaproveita a
  imagem anterior (achado no E2E, v0.20.6).
- **Rollback manual.** O workflow `hermes-rollback`, gerado por `hermes init`, roda
  `hermes rollback --ambiente X`. Em prod, a aprovação continua obrigatória (PRD001).

- **Concorrência com builds novos** (achado no E2E, v0.20.1):
  - Quando um rollback entra no ambiente, os PRs de promoção abertos para ele são refeitos
    sobre a `main`, com o mesmo conteúdo. Sem isso, o PR ficava em conflito, o GitHub não rodava
    o CI e ninguém o reabria.
  - Quando uma promoção entra no ambiente, os PRs de rollback abertos para ele são fechados como
    obsoletos. Assim, um rollback antigo não leva o ambiente de volta depois de um build mais novo.

**Consequências.** Toda reversão é um PR com trilha. O smoke em contêiner valida a imagem, não
o ambiente; com cluster, configure `urls` para testar o ambiente real.

**Atualização.** `smoke: true` num ambiente sem nenhum target com check em `alvos.smoke` passa sem
testar nada. O CI avisa (CFG014, sem bloquear). Com ao menos um check, os targets sem check
continuam pulados.

**Atualização ([ADR 0028](0028-entrega-reconciliada.md)).** O digest que um rollback tira do ambiente
fica em quarentena: "até o próximo build" não o traz de volta. O rollback vai para o último digest não
rejeitado, aceita `target` e `digest`, e o merge dele roda o smoke dos targets que voltaram. A promoção
que entra só fecha o rollback dos mesmos targets.
