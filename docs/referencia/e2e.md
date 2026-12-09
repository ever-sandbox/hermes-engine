# E2E do engine

Os testes de `tests/unit` e `tests/integration` decidem rápido, mas tudo em volta é falso. O E2E
(`tests/e2e`) roda o **CLI de verdade**, como os jobs do `ci.yml` rodam, com Dagger, registry, git
e cosign de verdade. É hermético: não toca na org, nos sandboxes, no GHCR nem em secrets.

## Rodar

Precisa de `docker` ou `podman`, `git` (2.38+), `openssl` e internet para baixar as imagens das
ferramentas (leitura anônima).

```bash
uv run --group e2e pytest -m e2e tests/e2e              # tudo
uv run --group e2e pytest -m e2e tests/e2e -k hotfix    # um assunto
E2E_LOGS=e2e-saida/logs uv run --group e2e pytest -m e2e tests/e2e   # guarda os logs
```

O `uv run pytest` de sempre não roda o E2E (marcador `e2e`). Ele cria uma rede e três contêineres
`hermes-e2e-<aleatório>-*` e os apaga no fim. Se o processo for morto, apague-os à mão.
`E2E_CONTAINER_CLI` força `docker` ou `podman`.

O E2E **não roda sozinho** (ADR 0036, adendo de 09/12/2026): nem no PR, nem à noite, nem antes
da tag. Ele demora demais para o ciclo do dia a dia. A versão é validada no ciclo real dos
repositórios sandbox (PR, entrega até prod, migração, rollback). O workflow `e2e` continua
disponível só por disparo manual (Actions → e2e → Run workflow), para quem quiser investigar
um defeito da entrega. Roda em quatro partes paralelas (cerca de 20 min cada). O artefato
`e2e-<parte>` tem o JUnit e, por cenário, o log, o evento e os relatórios de cada job.

## Antes de cada versão

Antes de criar a tag `hermes/vX.Y.Z`:

1. Abra e faça o merge do PR da versão (`chore: versão X.Y.Z`). O PR renomeia a seção "Em
   desenvolvimento" do `CHANGELOG.md` para `## vX.Y.Z (dd/mm/aaaa)` (o guard `changelog` cobra).
2. Crie a tag no commit da `main` da versão, **leve** (`git tag hermes/vX.Y.Z <commit>`, sem `-a`). Tag anotada não serve: o `job.workflow_sha` vira o SHA do objeto da tag, o `uvx` não acha o commit e todo job falha (aconteceu na v0.38.0, que ficou inutilizável; use a v0.38.1).
3. A tag dispara o workflow `release`, que cria a Release do GitHub com a seção da versão no
   `CHANGELOG.md` (`uv run python -m tools.changelog hermes/vX.Y.Z` mostra o texto antes).
4. Valide no anel 0: o `hermes bump` abre o PR nos sandboxes; rode um ciclo real (PR, entrega
   até prod) antes de o anel 2 receber a versão.

## O que é real e o que é imitado

| Peça | No E2E |
|---|---|
| CLI do Hermes | Real, processo separado, sem opção de teste. |
| Workflows (`ci.yml`, `promote.yml`, `rollback.yml`) e callers do `hermes init` | Reais: o `lab/workflow.py` lê o YAML e roda cada job com o `env`, o `if`, as `permissions`, os artefatos e o SHA-256 que ele declara. |
| Dagger / BuildKit | Real, engine próprio do laboratório, na versão do SDK. |
| Registry | Real (distribution), com senha: só entra o token de job com `packages`. |
| crane, kustomize, kubeconform, gitleaks, syft, curl, Node | Reais, as imagens que o engine fixa. |
| cosign | Binário oficial; confere os argumentos do Hermes. O **emissor** do certificado é uma autoridade local com os mesmos campos do Fulcio, e não há Rekor. |
| git | Real, inclusive o `fetch` do job e as junções da fila. |
| API do GitHub (REST e GraphQL) | Imitada sobre git bare + JSON em disco, com as permissões de cada token como na documentação. |
| Apps Hermes Entrega e Leitura | Tokens imitados com as permissões e os repositórios pedidos no `create-github-app-token`; revogados no fim do job (ou pelo `hermes leitura`). |
| semgrep, trivy | Imitados (relatório vazio): dependem de regras e bancos baixados na hora. |
| Teams | Imitado (recebe os avisos). |
| Runner, concorrência, environments, rulesets no servidor | Imitados: os jobs rodam em sequência. |
| Cluster / Argo CD | Fora: o smoke sobe a imagem promovida em contêiner. O CD só aparece como quem posta o GitHub Deployment (ADR 0031). |

**Por que não há chave de teste no engine.** O laboratório muda a rede em volta do processo, não o
código: `HTTPS_PROXY` e `SSL_CERT_FILE` (do Python e do OpenSSL) levam `api.github.com` ao servidor
local, que recusa e anota qualquer outro destino; o espelho e o registry sem TLS são configuração
do engine do Dagger do laboratório. Nenhuma variável, opção ou URL alternativa existe em `src/`
(há teste para isso), então não há o que ligar em produção.

## Cenários

| Arquivo | O que prova |
|---|---|
| `test_cycle.py` | PR → fila → main → dev → homolog → candidata → aceite → produção → tag e Release, sempre o mesmo digest. |
| `test_smoke_rollback.py` | Smoke reprovado, rollback automático, quarentena, segundo rollback, liberação e rollback manual da produção. |
| `test_order.py` | Dois pushes próximos, push perdido retomado, execução antiga que não regride. |
| `test_dead_jobs.py` | Job morto (SIGKILL) em cada etapa, com reexecução e com retomada pelo push seguinte. |
| `test_cache.py` | Imagem reaproveitada com prova e recusada sem prova. |
| `test_production.py` | Base do Kustomize que muda a produção, sidecar por tag, digest sem assinatura ou fora da candidata. |
| `test_people.py` | Quatro olhos com três pessoas e afrouxamento do ciclo (GOV010). |
| `test_hotfix.py` | Hotfix com pós-mortem e linha de manutenção de ponta a ponta. |
| `test_trust.py` | PAT proibido, org ilegível, relatório adulterado, `engine-ref` divergente. |
| `test_deploy.py` | Confirmação da implantação: o CD imitado posta o GitHub Deployment e a cadeia segue; sem ele, DPL001, nada segue e o push seguinte retoma. |
| `test_private_org.py` | `.github` privado lido pela App Hermes Leitura antes do código do PR, token revogado, aprovador por time. |

## Escrever um cenário

Use a fixture `world`: uma cópia do mundo com a primeira versão dos dois targets em produção.
`world.commit` põe código na main, `world.deliver` entra um PR do Hermes, `world.ci` e
`world.enter` rodam o CI de PR e a fila. Confira o **estado** (`deployed`, `open`, `digest`,
`git_tags`), não só o texto do log. Chamada nova à API que o laboratório não imita, permissão que
falta e acesso à rede reprovam o cenário sozinhos.
