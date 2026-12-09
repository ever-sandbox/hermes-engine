# GitHub Apps do Hermes

O Hermes usa GitHub Apps e aceita um PAT como reserva (ADR 0027). Sem nenhuma App, tudo funciona
só com o `HERMES_PAT`, com um aviso `⚠` em cada entrega.

## Permissões de cada App

### Hermes Entrega (só nos repos de produto)

| Permissão | Para quê (endpoint) |
|---|---|
| Contents: write | branch e arquivos do PR num commit só (`POST /git/trees`, `POST /git/commits`, `POST` e `PATCH /git/refs`, `DELETE /git/refs/...`), tag e Release (`POST /git/refs`, `POST /releases`) |
| Pull requests: write | `POST` e `PATCH /pulls`, `POST /pulls/{n}/requested_reviewers`, comentário e etiqueta em PR (`POST /issues/{n}/comments`, `/labels`), auto-merge (GraphQL `enablePullRequestAutoMerge`, junto com Contents) |
| Members (org): read | revisão pedida a um time (`team_reviewers`) e `GET /orgs/{org}/teams/{time}/memberships/{user}` |
| Metadata: read | obrigatória em toda App |

### Hermes Governança (repos governados, engine e `.github`)

| Permissão | Para quê (endpoint) |
|---|---|
| Administration: write | `PATCH /repos/{r}`, `POST` e `PUT /rulesets`, `PUT /environments/{e}`, `POST` e `DELETE .../deployment-branch-policies` |
| Actions: read | `GET /environments/{e}` e as políticas de branch dele |
| Environments: read | `GET /environments/{e}/secrets/{s}` e `/variables/{v}` (só o nome) |
| Secrets: read | `GET /repos/{r}/actions/secrets/{s}` (só o nome) |
| Variables: write | `POST` e `PATCH /repos/{r}/actions/variables` (liga a App no workflow) |
| Contents: write, Pull requests: write, Workflows: write | `hermes-org.yml` e o workflow de governança no `.github`, direto ou por PR; leitura do `hermes.yml` dos repos |
| Organization variables: write | `GET`, `POST` e `PATCH /orgs/{org}/actions/variables` |
| Organization secrets: read | `GET /orgs/{org}/actions/secrets/{s}` (só o nome) |
| Metadata: read | `GET /repos/{r}/rules/branches/{b}` |

### Hermes Leitura (no `.github` e no engine)

Opcional com o `.github` público e sem aprovador por time. **Obrigatória com o `.github` privado**: sem
ela, os jobs não leem o `hermes-org.yml` e param (código 4, com a explicação).

| Job | O que lê | Quem recebe o token |
|---|---|---|
| Política e os jobs de gate | `hermes-org.yml` e membros dos times citados nele e no `hermes.yml` | só o passo `hermes leitura`, antes do checkout do PR; ele revoga o token no fim. O `hermes ci` recebe o resultado num arquivo do job, nunca o token nem a chave |
| Relatório, comentário, assinatura, entrega, status, `hermes-promover`, `hermes-rollback` | `hermes-org.yml` | o passo do comando (só Contents: read no `.github`); esses jobs não rodam código do PR |

| Permissão | Para quê (endpoint) |
|---|---|
| Members (org): read | `GET /orgs/{org}/teams/{time}/members`: aprovador por time (só no plano) |
| Contents: read | `hermes-org.yml` com o `.github` privado; código do `hermes-engine` privado ou interno |

### Engine privado ou interno

Todo job do Hermes faz checkout do engine, no commit do workflow reutilizável, na pasta
`.hermes-engine` (o Hermes ignora essa pasta nos gates), e roda `uvx --from ./.hermes-engine hermes`.
O checkout usa o token da Leitura (só Contents: read do engine) quando a App está configurada; se
ela não está, ou não está instalada no engine, usa o `GITHUB_TOKEN`, que basta para o engine
público. Nenhum passo que roda comando recebe esse token, só o checkout do engine
(`persist-credentials: false`). Com o engine privado ou interno, configure:

1. A App Leitura instalada no `hermes-engine` também (`hermes apps conferir` avisa se faltar).
2. `HERMES_LEITURA_CLIENT_ID` e `HERMES_LEITURA_CHAVE` na org, visíveis a todos os repositórios
   que usam o Hermes e ao `.github`.
3. Os callers repassando `HERMES_LEITURA_CHAVE`, inclusive o `hermes-governanca` do `.github`
   (copie a linha dos templates).
4. No `hermes-engine`: *Settings → Actions → General → Access: Accessible from repositories in
   the organization* (sem isso, nenhum repositório alcança os workflows reutilizáveis).
5. Ícone dos PRs: o GitHub não mostra imagem de repositório privado. Use `identidade.icone` com
   uma URL acessível ou `icone: ""` (sem ícone).
6. Devs, no `make` dos repositórios criados pelo `hermes novo`: o `uvx` baixa o engine com as
   credenciais do git de quem roda; uma vez, `gh auth login && gh auth setup-git`.

## Secrets e variables

| Nome | Onde | Quem cria |
|---|---|---|
| `HERMES_ENTREGA_CHAVE` | environment `hermes-entrega` de cada repo. **Nunca** na org nem no repo | pessoa |
| `HERMES_ENTREGA_CLIENT_ID` | variable da org | pessoa |
| `HERMES_ENTREGA_AMBIENTE` | variable do repo | `setup org` |
| `HERMES_GOVERNANCA_CHAVE` | environment `hermes-governanca` do `.github` | pessoa |
| `HERMES_GOVERNANCA_CLIENT_ID` | variable da org | pessoa |
| `HERMES_GOVERNANCA_AMBIENTE` | variable do `.github` | `setup org` |
| `HERMES_LEITURA_CHAVE` | secret da org (só lê; visível aos repos governados) | pessoa |
| `HERMES_LEITURA_CLIENT_ID` | variable da org | pessoa |
| `HERMES_PAT` | secret (reserva) | opcional |

Com o `.github` privado ou o engine privado/interno, os callers `hermes-promover`,
`hermes-rollback` e `hermes-governanca` também repassam `HERMES_LEITURA_CHAVE` (copie a linha dos
templates). Com os dois públicos, nada muda.

## Migração, na ordem

1. Lance a versão nova do engine e atualize cada repo num PR: `engine.ref`, tag do `uses:`,
   `engine-ref`, `pull-requests: write` e `HERMES_ENTREGA_CHAVE` nos callers. Se o repo já tem os
   callers, copie as linhas novas dos templates (o `hermes init` não sobrescreve). Confira com
   `hermes doctor`. Nada muda ainda: vale o PAT.
2. Atualize `engine.ref` no `hermes-org.yml` e rode `hermes setup org ORG --config F --apply`. Ele
   cria os environments protegidos, o ruleset das tags e o do `.github`.
3. Crie e instale as Apps com `hermes apps criar` e confira com `hermes apps conferir`. As chaves
   ficam em `~/.hermes-apps/<org>/`. Inclua o engine em `governanca.repositorios`: a Governança
   precisa dele para proteger as tags. App criada antes da v0.32 precisa ganhar Variables e
   Environments (aceite a permissão nova na instalação).
4. Guarde a chave da Governança no environment do `.github` e a da Entrega no de cada repo; por
   fim, as variables `*_CLIENT_ID`:

   ```bash
   gh secret set HERMES_GOVERNANCA_CHAVE --repo acme/.github --env hermes-governanca < gov.pem
   gh secret set HERMES_ENTREGA_CHAVE --repo acme/loja --env hermes-entrega < entrega.pem
   gh variable set HERMES_ENTREGA_CLIENT_ID --org acme --visibility all
   ```

5. Rode `setup org --apply` de novo: ele cria as variables `*_AMBIENTE`. Aceite o PR que ele abrir
   no `.github`.
6. Faça uma entrega e confira: o PR tem a App como autora e o aviso `⚠` sumiu.
7. Com **todos** os repos na versão nova, publique `governanca.permitir_pat: false`. O plano mostra
   quem ficaria sem token.
8. Apague o secret `HERMES_PAT` da org e dos repos e revogue o PAT. Só aqui a proteção é completa.

Para voltar atrás no passo 7, um PR no `.github` com `permitir_pat: true` basta.
