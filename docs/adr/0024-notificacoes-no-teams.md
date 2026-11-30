# 0024 — Notificações no Teams

> Canais nomeados e config por repo/target: ver [ADR 0025](0025-canais-do-teams-por-contexto.md),
> que estende as seções **Segredo** e **Config** abaixo.

**Contexto.** Quem aprova produção, aceita uma candidata ou acompanha um hotfix só fica sabendo
pelo e-mail do GitHub (pedido de revisão). Falhas na `main` e rollbacks passam despercebidos
até alguém abrir o Actions. Os times já conversam num canal do Microsoft Teams.

**Decisão.** O Hermes avisa no Teams, por webhook, os fatos que **ele já conhece** durante a
entrega. Nada novo é consultado só para notificar (exceto quem aprovou um merge de promoção).

| Evento | Quando | Onde dispara |
|---|---|---|
| `aprovacao_pendente` | PR de promoção para ambiente não automático, PR da candidata (aceite) e PR de produção abertos | `hermes promote` (cadeia e sob demanda) |
| `promovido` | Merge de um PR de promoção: ambiente, versões e quem aprovou | `hermes promote` no push da `main` |
| `falha` | Build/gates na `main` falharam (status `Hermes CI` vermelho em push) ou smoke falhou depois da promoção | `hermes status`, `hermes promote` |
| `hotfix` | PR urgente aberto e o merge dele em produção | `hermes promote` |
| `rollback` | PR de rollback aberto (manual ou por smoke) e o merge dele | `hermes rollback`, `hermes promote` |
| `release` | Tags e GitHub Releases criados depois da produção | `hermes promote` |

- **Formato:** Adaptive Card 1.4 no envelope `message` aceito pelo webhook do Teams
  (Workflows/Power Automate), com a identidade do Hermes (`Brand`: ícone, organização,
  versão), fatos (repositório, ambiente, versões, quem aprova/aprovou) e botões "Abrir PR",
  "Ver execução" e "Documentação". A montagem é função pura (`domain/notification_card.py`).
- **Segredo:** a URL do webhook é o secret `HERMES_TEAMS_WEBHOOK` (da org; um secret do repo
  com o mesmo nome manda o repo para outro canal). Nunca vai para YAML, log ou mensagem de erro.
  Os workflows reutilizáveis recebem o secret opcional `teams-webhook` e o passam por `env:` só
  aos passos que notificam (`hermes promote`, `hermes status`, `hermes rollback`); nunca ao
  passo `hermes ci`, que roda código do PR.
- **Config:** `notificacoes.teams` no `hermes-org.yml` (`ligado`, `eventos`) e, opcionalmente,
  no `hermes.yml`. Sem lista, valem todos os eventos. A lista do repo substitui a da org;
  `ligado: false` na org desliga todos os repos, no repo desliga só ele.
- **Nunca quebra a entrega:** os casos de uso só registram avisos numa caixa de saída; o envio
  acontece no fim do comando. Sem secret, nada é enviado (uma linha no log). Timeout curto,
  uma nova tentativa em 429/5xx (respeitando `Retry-After`, até 5 s) e falha vira linha `⚠`
  (anotação do run), com código de saída inalterado.
- `hermes notificar teste` manda um card de exemplo para o admin validar o webhook.

**Fora (por enquanto).**
- Falha de CI em PRs do Hermes (promoção, candidata): o check fica vermelho também enquanto
  espera aprovação (PRD001/ACE001), e avisar isso seria ruído; `aprovacao_pendente` cobre.
- Falha de deploy no cluster: o Hermes não faz o deploy (GitOps); o smoke é o sinal dele.
- Smoke que não pôde rodar (infraestrutura): vira `falha` pelo `hermes status` (job vermelho).
- Aceite registrado (merge da candidata): o aviso seguinte é o `aprovacao_pendente` da produção.

**Consequências.** O time vê no canal o que precisa de ação sem abrir o GitHub. O contrato é
estrito: o bloco `notificacoes` só pode entrar no `hermes-org.yml` **depois** que todos os repos
governados usarem um engine que o conheça (versões antigas recusariam a chave). Ligar os
avisos não exige mexer no YAML: basta criar o secret e atualizar os callers para passar
`teams-webhook`.
