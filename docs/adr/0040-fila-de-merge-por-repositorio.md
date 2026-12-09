# 0040 — Fila de merge escolhida pelo repositório

**Status.** Aceito (09/12). Em vigor desde a v0.45.0. Complementa a ADR 0018.

**Contexto.** A fila de merge (ADR 0018) era uma chave só da org (`governanca.fila_de_merge`):
todos os repositórios governados com ela, ou todos sem. Um repositório novo, com um time só e
poucos PRs, paga o custo da fila (cada PR roda o CI duas vezes, um merge por vez) sem ganhar
muito; um repositório com muitos PRs concorrentes precisa dela. O time quer começar sem e ligar
quando o volume pedir, sem esperar uma decisão da org inteira.

**Decisão.**

1. O `hermes.yml` ganha `fila_de_merge: true | false` (opcional). Ausente, vale o
   `governanca.fila_de_merge` da org, como antes.
2. O pedido do `hermes novo` (portal) ganha o mesmo campo, que vai para o `hermes.yml` gerado.
3. A governança (`hermes setup org`, todo dia e a cada mudança no `hermes-org.yml`) lê o
   `hermes.yml` da branch padrão de cada repositório e monta o ruleset `hermes-main` com a fila
   que ele escolheu. Mudou o `hermes.yml`: vale na próxima governança (ou rodando o workflow
   `hermes-governanca` do `.github` à mão).
4. **Só endurece (ADR 0004).** Desligar a fila afrouxa a proteção. A org decide se o repositório
   pode escolher: `governanca.fila_de_merge_no_repo` (padrão `true`). Com `false`, o valor do
   `hermes.yml` é ignorado e o passo da governança diz isso.
5. O squash continua obrigatório, com ou sem fila: versão e promoção leem o commit único que
   entra na `main`.

**Consequências.**

- Sem a fila, um PR verde de antes de uma mudança na `main` (por exemplo, um congelamento em
  `ciclo.entrega.pausar`) pode entrar com o check antigo: é o caso que a ADR 0018 fechou. Quem
  desliga a fila aceita esse risco; a mudança no `hermes.yml` passa por PR, como qualquer código.
- Nada muda para quem não declara o campo.
