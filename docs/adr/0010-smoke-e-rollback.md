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

**Atualização ([ADR 0031](0031-implantacao-confirmada.md)).** Com `urls`, o smoke chamava o ambiente
antes de o CD aplicar a promoção e media a versão anterior. Com `implantacao.confirmar`, o smoke só
roda depois de um GitHub Deployment `success` do commit; sem ele, o smoke por URL não é confiável.

**Atualização: cada um responde pelo que mudou.**
- **Escopo do smoke.** Depois de uma promoção, são testados (e, se falharem, voltam) os targets que
  ela mudou e os de promoções anteriores que esta execução levaria adiante sem que a entrega deles
  tenha terminado (falhou, foi cancelada ou ainda roda). Os demais ficam de fora: target alheio
  instável não é revertido, não vai para a quarentena nem para a cadeia. Dependentes não entram: o
  grafo é de código, e o dependente com imagem é reconstruído e promovido junto.
  - "Terminou" = o `Hermes CI` do push com a descrição `entrega concluída`. O da fila de merge, no
    mesmo commit, não serve. Commits de engines anteriores não a têm: na primeira promoção depois de
    atualizar, o que ainda espera o próximo ambiente é testado uma vez.
  - Target com rollback aberto no ambiente não segue para o próximo; os outros seguem. Fechar esse PR
    é a decisão de deixá-lo seguir.
  - A execução ultrapassada por outra testa o que ela mesma mudou antes de passar a vez.
- **Retentativa.** São três tentativas antes de reprovar ou de declarar a infraestrutura fora do ar.
- **Infraestrutura ou app.** A imagem é baixada antes. Não baixou = infraestrutura: nada volta. Depois
  disso, serviço que morre, não abre a porta em 180 s, não tem comando ou não responde = falha do app.
  Na URL do ambiente, nome que não resolve é infraestrutura.
- **Sem cache.** O health é sempre refeito, mesmo com um engine Dagger persistente.
- **Rollback sem target** volta os targets que a última promoção ainda em vigor pôs no ambiente: ele
  fica como estava antes dela. `*` volta todos, cada um ao seu último digest não rejeitado.
