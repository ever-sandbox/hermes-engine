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
- **Merge de rollback.** Suspende a cadeia até o próximo build.
- **Rollback manual.** O workflow `hermes-rollback`, gerado por `hermes init`, roda
  `hermes rollback --ambiente X`. Em prod, a aprovação continua obrigatória (PRD001).

**Consequências.** Toda reversão é um PR com trilha. O smoke em contêiner valida a imagem, não
o ambiente; com cluster, configure `urls` para testar o ambiente real.
