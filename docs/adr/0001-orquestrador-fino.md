# 0001 — Orquestrador fino, lógica no engine

**Contexto.** Quando a lógica vai para o YAML do CI ou para scripts do orquestrador, ela vira
arquivos enormes, sem testes e impossíveis de reproduzir localmente. O pipeline também acaba
definido duas vezes.

**Decisão.** O GitHub Actions (runner `ubuntu-latest` por enquanto) só dispara e publica. Cada
`run:` é uma única chamada ao `hermes`/`dagger call`. Toda decisão fica em Python, no engine.

**Consequências.** Paridade local = CI e lógica testável. Trocar de orquestrador custa só a
camada fina. O guard `workflows` reprova `run:` com lógica. O cache frio no runner hospedado
precisa ser medido desde o início.
