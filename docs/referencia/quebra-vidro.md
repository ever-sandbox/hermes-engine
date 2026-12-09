# Quebra-vidro: quando o próprio Hermes não responde

Na branch padrão, todo merge passa pelo `Hermes CI` (ruleset `hermes-main`). Se o **próprio
Hermes** cair (engine quebrado, runner fora, GitHub Actions parado) e uma correção não puder
esperar, um time pequeno da org pode **passar por cima do ruleset**. Isso é o quebra-vidro
(ADR 0036, seção 6). Ele é um caminho de emergência, não um atalho: cada uso abre uma issue de
pós-mortem, com prazo.

```mermaid
flowchart LR
    A[Hermes fora do ar] --> B[Pessoa do time hermes-emergencia<br/>faz o merge com bypass]
    B --> C[push na main]
    C --> D[workflow hermes-quebra-vidro]
    D --> E[issue quebra-vidro: sha7 título<br/>etiqueta hermes:quebra-vidro]
    D --> F[aviso no Teams]
    E --> G[4 horas: voltar ao normal<br/>48 horas: pós-mortem]
```

## O que acontece em cada uso

No push da branch padrão, o workflow `hermes-quebra-vidro` olha cada commit que entrou:

| Como o commit entrou | Resultado |
|---|---|
| PR com o `Hermes CI` **verde** no último commit | nada (caminho normal) |
| PR com o `Hermes CI` vermelho, pendente ou ausente | issue de pós-mortem |
| Sem PR (push direto) | issue de pós-mortem |

A issue:

- tem o título `quebra-vidro: <sha7> <título do commit>` e a etiqueta `hermes:quebra-vidro`;
- fica com **quem fez o merge** (ou o push). Bot, ou pessoa sem acesso, não recebe issue: ela
  abre sem responsável e cita a pessoa no texto;
- traz os prazos: **4 horas** para voltar ao normal (o próximo PR entra com o `Hermes CI` verde)
  e **48 horas** para o pós-mortem;
- traz as perguntas do pós-mortem: o que aconteceu, por que o Hermes não serviu, o que foi feito e
  o que muda para não precisar de novo;
- é **uma por commit**: rodar o workflow de novo acha a issue que já existe (aberta ou fechada) e
  não abre outra.

Com o Teams configurado, sai também o aviso `quebra_vidro` (com o botão da issue), pelo mesmo
canal dos outros avisos (org → repo → target). Para desligar só ele, liste os eventos que quer em
`notificacoes.teams.eventos`.

A auditoria **nunca muda o veredito** da entrega: é um workflow à parte, fora do `Hermes CI`, e
falha dela vira aviso no job. Se ela falhar (o GitHub fora, por exemplo), rode o job de novo.

## Como ligar (time da plataforma)

### 1. Crie o time

Poucas pessoas, de plantão. O time é **fechado** (`closed`) e só quem decide sobre emergências
entra nele.

```bash
gh api -X POST orgs/<org>/teams -f name=hermes-emergencia -f privacy=closed \
  -f description="Quebra-vidro do Hermes (ADR 0036): bypass do ruleset da main"
gh api -X PUT orgs/<org>/teams/hermes-emergencia/memberships/<pessoa> -f role=member
```

### 2. Ligue no `hermes-org.yml`

```yaml
governanca:
  repositorios: [pagamentos-api]
  quebra_vidro:
    time: hermes-emergencia
```

Contrato estrito: só adicione o campo depois que todos os repositórios usarem um engine que o
conheça.

### 3. Rode o `hermes setup org`

```bash
hermes setup org <org> --config hermes-org.yml            # plano
hermes setup org <org> --config hermes-org.yml --apply    # aplica
```

O plano mostra:

- `ok time hermes-emergencia`: o time existe; o ruleset `hermes-main` de cada repositório
  governado ganha o time como **único** bypass (`bypass_mode: always`). Os outros rulesets
  (`.github`, tags do engine, linhas `release/**`) continuam sem bypass;
- `pendente time hermes-emergencia`: o time não existe. O ruleset fica **sem** bypass até você
  criar o time e rodar de novo;
- `pendente <repo> quebra-vidro`: falta o caller `.github/workflows/hermes-quebra-vidro.yml`
  no repositório. Sem ele, o bypass passa **sem** issue de pós-mortem.

### 4. Ponha o caller em cada repositório

O `hermes init` gera `.github/workflows/hermes-quebra-vidro.yml` (e nunca sobrescreve o que já
existe). Num repositório que já usa o Hermes, rode `hermes init` de novo ou copie:

```yaml
name: hermes-quebra-vidro
on:
  push:
    branches: [main]
permissions:
  contents: read
  pull-requests: read
  statuses: read
  issues: write   # issue de pós-mortem
jobs:
  quebra-vidro:
    uses: <org>/hermes-engine/.github/workflows/quebra-vidro.yml@hermes/vX.Y.Z
    with:
      engine-ref: hermes/vX.Y.Z
    secrets:
      HERMES_LEITURA_CHAVE: ${{ secrets.HERMES_LEITURA_CHAVE }}
      teams-webhook: ${{ secrets.HERMES_TEAMS_WEBHOOK }}
      teams-canais: ${{ secrets.HERMES_TEAMS_CANAIS }}
```

Por que um caller à parte: é o único lugar que pede `issues: write`. Se o pedido estivesse no
`ci.yml`, um caller antigo (sem a permissão) faria o GitHub recusar iniciar o CI do repositório.
O robô de bump troca a versão deste caller junto com os outros.

## Quando usar (time de emergência)

1. Confirme que o problema é **do Hermes**, e não do código: um vermelho de classe `infra` diz
   "tente de novo" (ADR 0032). Tente de novo primeiro.
2. Faça o merge com bypass só do que não pode esperar.
3. Abra a issue `quebra-vidro: ...` que chegou para você e cumpra os prazos: em até 4 horas a
   main volta ao caminho normal; em até 48 horas o pós-mortem está respondido e a issue fechada.

## Limites

- O Hermes vê **como** o commit entrou (sem PR, ou sem o `Hermes CI` verde no PR), não **quem**
  usou o bypass. Admin da org que passa por cima do ruleset também abre issue.
- Merge com o `Hermes CI` verde mas **sem as aprovações** (bypass só da revisão) não abre issue.
- Só a branch padrão é auditada; as linhas `release/**` não têm bypass.
