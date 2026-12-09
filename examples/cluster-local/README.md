# Cluster local com Argo CD

Um Kubernetes de verdade, rodando na sua máquina, que faz o deploy dos ambientes do Hermes
(`dev`, `homolog`, `prod`) a partir dos overlays Kustomize que o Hermes atualiza por PR.

Hoje, quando o Hermes promove uma imagem, ele só muda um arquivo no git. Este exemplo mostra a
outra metade: o **Argo CD** lê esse arquivo e coloca a imagem nova para rodar.

## Como funciona

Cada promoção do Hermes é um PR que troca o digest da imagem em
`infra/kubernetes/kustomize/<target>/overlays/<env>/kustomization.yaml`. Quando o PR entra na
`main`, o Argo CD percebe a mudança (ele olha o git a cada 60s) e atualiza o Deployment. O
Kubernetes então troca o pod antigo por um novo, com o digest novo.

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Dev / aprovador
    participant GH as GitHub (main)
    participant Argo as Argo CD (no cluster)
    participant K8s as Kubernetes
    participant Reg as ghcr.io

    Dev->>GH: merge do PR de promoção<br/>(overlays/dev: digest novo)
    loop a cada 60s
        Argo->>GH: lê os overlays da main
    end
    Argo->>Argo: kustomize build → diferença no Deployment (OutOfSync)
    Argo->>K8s: aplica o Deployment com image@sha256:novo
    K8s->>Reg: baixa a imagem pelo digest
    K8s->>K8s: sobe o pod novo; /health responde → derruba o antigo
    Argo-->>Dev: Application Synced / Healthy
```

O que o `up.sh` monta:

| Peça | O que faz |
|---|---|
| Cluster kind `hermes` | Kubernetes dentro de um contêiner (podman ou docker). |
| Argo CD (versão fixa no script) | Instalado pelo manifest oficial, no namespace `argocd`. A verificação GPG de commits fica desligada (não é usada aqui e economiza inotify). |
| ApplicationSet `hermes-ambientes` | Varre `infra/kubernetes/kustomize/*/overlays/*` de cada repo da lista e cria **uma Application por repo × target × ambiente**. |
| Namespace `<repo>-<env>` | Onde cada ambiente roda. Ex.: `sandbox-single-dev`, `demo-varejo-loja-prod`. |
| Sincronização automática | `prune` (apaga o que saiu do git), `selfHeal` (desfaz mudança feita na mão) e `CreateNamespace`. |
| Secret `registry-pull` | Só se `GHCR_TOKEN` estiver definido: deixa o cluster baixar imagens privadas do GHCR. |

Nome de cada Application: `<repo>-<target>-<env>`, por exemplo `sandbox-single-root-homolog`
ou `demo-varejo-loja-loja-api-prod`.

## Pré-requisitos

- **podman** (ou docker). Com podman sem root, o cgroup v2 precisa delegar `cpu`, `memory` e
  `pids` ao seu usuário (confira com
  `cat /sys/fs/cgroup/user.slice/user-$(id -u).slice/user@$(id -u).service/cgroup.controllers`).
- **Limite de inotify** de pelo menos 512. O padrão de muitas distros (128) acaba no meio da
  subida e os pods caem com "too many open files". Confira com
  `cat /proc/sys/fs/inotify/max_user_instances`; se for menor, rode uma vez (precisa de root):

```bash
sudo sysctl -w fs.inotify.max_user_instances=512
echo fs.inotify.max_user_instances=512 | sudo tee /etc/sysctl.d/99-kind.conf   # mantém após reiniciar
```

- **kind** e **kubectl** no `PATH`. Exemplo de instalação em `~/.local/bin` com checksum:

```bash
cd "$(mktemp -d)"
curl -fsSLO https://github.com/kubernetes-sigs/kind/releases/download/v0.33.0/kind-linux-amd64
curl -fsSLO https://github.com/kubernetes-sigs/kind/releases/download/v0.33.0/kind-linux-amd64.sha256sum
sha256sum -c kind-linux-amd64.sha256sum && cp kind-linux-amd64 ~/.local/bin/kind
curl -fsSLO https://dl.k8s.io/release/v1.37.0/bin/linux/amd64/kubectl
echo "$(curl -fsSL https://dl.k8s.io/release/v1.37.0/bin/linux/amd64/kubectl.sha256)  kubectl" | sha256sum -c \
  && cp kubectl ~/.local/bin/kubectl
chmod +x ~/.local/bin/kind ~/.local/bin/kubectl
```

- **Token do GitHub** com leitura de pacotes, se as imagens forem privadas (as do sandbox são).
  O jeito mais fácil é o do `gh`: `gh auth token`. O token fica só na memória do script e no
  Secret dentro do cluster; nada é gravado no repositório.

## Subir

```bash
cd examples/cluster-local
GHCR_TOKEN=$(gh auth token) ./up.sh
```

Leva uns 3 a 5 minutos na primeira vez. Pode rodar de novo quando quiser: o script só ajusta o
que falta (por exemplo, se apareceu um target novo, ele cria o Secret no namespace novo).

### Quais repositórios

Por padrão, os de [`repos.txt`](repos.txt): os dois sandboxes (`sandbox-single` e
`demo-varejo-loja`), um por linha. Um nome sozinho vira `https://github.com/<org>/<nome>`, e a
`<org>` padrão é a mesma do `origin` deste checkout do hermes-engine. Para usar outra org, defina
`HERMES_ORG`. Um URL completo é usado como está. Para trocar a lista sem editar o arquivo:

```bash
GHCR_TOKEN=$(gh auth token) ./up.sh <repo-a> https://github.com/<outra-org>/<repo-b>
# ou
HERMES_ORG=<org> HERMES_REPOS="<repo-a> <repo-b>" ./up.sh
```

Outras variáveis: `HERMES_REVISION` (branch, padrão `main`), `CLUSTER_NAME` (padrão `hermes`),
`REGISTRY` (padrão `ghcr.io`). Os repositórios precisam ser públicos (o Argo CD lê sem senha).

## Ver o estado

```bash
./status.sh
```

Mostra cada Application com `SYNC`/`HEALTH`, o commit da `main` que está aplicado e, para cada
Deployment, o digest pedido no overlay e o digest do pod que está rodando (os dois devem ser
iguais).

## Abrir a UI do Argo CD

```bash
kubectl --context kind-hermes -n argocd port-forward svc/argocd-server 8080:443
```

Abra <https://localhost:8080> (o navegador vai reclamar do certificado; pode aceitar, é local).
Usuário `admin`. A senha inicial é gerada na instalação:

```bash
kubectl --context kind-hermes -n argocd get secret argocd-initial-admin-secret \
  -o jsonpath='{.data.password}' | base64 -d; echo
```

## Ver o `/health` de um ambiente

Os apps escutam na porta 8080 do contêiner. Com port-forward direto no Deployment:

```bash
kubectl --context kind-hermes -n sandbox-single-dev port-forward deploy/servico 18080:8080
# em outro terminal:
curl -s http://localhost:18080/health
```

Para o monorepo, use o Service (porta 80), por exemplo:

```bash
kubectl --context kind-hermes -n demo-varejo-loja-dev port-forward svc/loja-api 18081:80
curl -s http://localhost:18081/health
```

## Testar uma promoção

1. Promova uma imagem com o Hermes (ou faça merge de um PR que troque o digest de um overlay).
2. Espere até 60s e rode `./status.sh`: a Application passa por `OutOfSync`/`Progressing` e
   volta para `Synced`/`Healthy` com o digest novo no pod.
3. Para forçar sem esperar: na UI, botão **Refresh** da Application.

## Avisar o Hermes que a promoção foi implantada

Sem aviso, o Hermes não sabe quando o Argo CD aplicou a promoção: com `urls` no smoke, ele pode
testar a versão anterior e seguir a cadeia (ADR 0031). Com o **Argo CD Notifications** (já vem na
instalação do Argo CD), cada Application posta no repositório um **GitHub Deployment**:

| Campo | Valor |
|---|---|
| `ref` | o commit da `main` que o Argo CD sincronizou |
| `environment` | `<env>/<target>`, das etiquetas `hermes/env` e `hermes/target` da Application |
| estado | `success` quando sincronizou e ficou `Healthy`; `failure` quando a sincronização falhou ou a saúde ficou `Degraded` |

```mermaid
sequenceDiagram
    autonumber
    participant GH as GitHub
    participant H as Hermes (job entrega)
    participant Argo as Argo CD
    GH->>H: merge do PR de promoção (dev)
    H->>GH: espera um Deployment "success" de dev (a cada 15 s, até o prazo)
    Argo->>GH: lê a main, sincroniza, pod saudável
    Argo->>GH: Deployment dev/<target>, ref = commit, "success"
    H->>GH: smoke, depois a promoção de homolog
```

Há dois jeitos de postar o Deployment, com os mesmos gatilhos e o mesmo formato. O `up.sh`
escolhe pela variável que você passar: a App, se houver; senão o token; sem nenhum, nada.

| Opção | O que você precisa | Quem posta |
|---|---|---|
| **A. App do CD** (preferida) | uma GitHub App com Deployments: escrita | o serviço `github` do Argo CD Notifications |
| **B. Token + relay** | um token com Deployments: escrita nos repositórios | o relay local `hermes-cd-relay`, chamado por webhook |

### Opção A: GitHub App do CD

1. Crie uma **GitHub App do CD** (não use as Apps do Hermes), com a permissão de repositório
   **Deployments: Read and write**, e instale nos repositórios da lista. Guarde o App ID, o
   Installation ID e a chave privada (`.pem`) fora do repositório.
2. Suba com as três variáveis (a chave só vai para um Secret dentro do cluster):

```bash
CD_APP_ID=<app-id> CD_APP_INSTALLATION_ID=<installation-id> CD_APP_KEY_FILE=~/cd-app.pem \
  GHCR_TOKEN=$(gh auth token) ./up.sh
```

3. No `hermes.yml` de cada repositório, ligue a espera (o padrão é desligado):

```yaml
ciclo:
  implantacao: {confirmar: true, prazo_minutos: 15}
```

O `up.sh` grava o `argocd-notifications-cm` com o serviço `github`, os modelos
`hermes-implantado` e `hermes-falhou` e os gatilhos de mesmo nome, e assina cada Application
gerada pelo ApplicationSet. Dois detalhes do modelo importam: `requiredContexts: []` (senão o
GitHub recusa o Deployment enquanto o `Hermes CI` do commit não termina) e `autoMerge: false`
(senão o GitHub tentaria fazer merge da branch padrão no commit).

### Opção B: token e relay (sem App)

O serviço `github` do Argo CD Notifications só aceita GitHub App. Quem tem só um token (por
exemplo, `gh auth token`) usa o **relay**: um script Python de poucas linhas
([`relay/relay.py`](relay/relay.py), só biblioteca padrão) que roda no namespace `argocd`. O
Notifications chama o relay por webhook, e o relay cria o Deployment e posta o estado na API do
GitHub, com os mesmos campos da opção A, inclusive `required_contexts: []` e `auto_merge: false`.

```mermaid
sequenceDiagram
    autonumber
    participant Argo as Argo CD Notifications
    participant R as hermes-cd-relay (argocd)
    participant GH as GitHub
    Argo->>R: webhook: repoURL, commit, <env>/<target>, estado
    R->>R: repositório na lista? commit completo? estado válido?
    R->>GH: POST /deployments (ref = commit, environment = <env>/<target>)
    R->>GH: POST /deployments/<id>/statuses (success ou failure)
```

```bash
CD_GITHUB_TOKEN=$(gh auth token) GHCR_TOKEN=$(gh auth token) ./up.sh
```

Depois, ligue a espera no `hermes.yml` como no passo 3 da opção A.

O que o `up.sh` faz com o token:

- grava o token **só** no Secret `hermes-cd-relay` (namespace `argocd`), passando por pipe: ele
  não vai para argumento de comando, arquivo do repositório nem log;
- sobe o Deployment e o Service `hermes-cd-relay` (o script vai num ConfigMap; mudou o script,
  o pod recomeça);
- deixa o relay aceitar **só** os repositórios da lista do `up.sh` (variável `ALLOW`, no
  formato `dono/repo`); outro repositório, commit abreviado, `environment` fora de
  `<env>/<target>` ou estado desconhecido recebem 400 e nada é postado;
- grava o `argocd-notifications-cm` com o serviço `webhook.hermes-cd` e assina cada Application
  (`notifications.argoproj.io/subscribe.<gatilho>.hermes-cd`).

O relay existe **só para o cluster local e demonstrações**: o Deployment fica no nome de quem é
dono do token. Numa org, use a opção A ou, se precisar do relay, o token de uma **conta de
serviço** com acesso só aos repositórios do CD. Para ver o que ele postou:
`kubectl --context kind-hermes -n argocd logs deploy/hermes-cd-relay` (uma linha por evento,
sem o token).

Para conferir: aba **Deployments** do repositório no GitHub, ou
`gh api repos/<org>/<repo>/deployments --jq '.[] | [.environment, .sha[:7]] | @tsv'`.

Sem App nem token, nada muda: o Argo CD continua aplicando e o Hermes, com
`confirmar: false`, segue como antes.

## Migrações de banco (PreSync)

O Argo CD roda o Liquibase num Job **antes** da aplicação subir (ADR 0037; referência em
[docs/referencia/banco.md](../../docs/referencia/banco.md)). O `banco.sh` monta isso no cluster
local com um target de exemplo, `exemplo-api`, cujos arquivos ficam em [`banco/`](banco), no
mesmo formato de um repositório de produto:

| Arquivo | O que é |
|---|---|
| `banco/infra/database/liquibase/exemplo-api/` | changelog do target: cria a tabela `cliente` e, com o label `pos`, carrega uma linha |
| `banco/infra/kubernetes/kustomize/exemplo-api/overlays/dev/` | overlay com o componente [`components/liquibase`](../../components/liquibase) e o ConfigMap `hermes-banco` |
| `banco/Dockerfile` | imagem de migração: `FROM hermes-liquibase` + a pasta do target |
| `banco/postgres.yaml` | o Postgres, no lugar do banco de verdade (fica fora da Application) |

```mermaid
sequenceDiagram
    autonumber
    participant Argo as Argo CD
    participant Job as Job exemplo-api-banco (PreSync)
    participant DB as Postgres
    participant App as Deployment exemplo-api
    Argo->>Job: cria o Job (hook PreSync)
    Job->>DB: validate, status, tag 0.1.0, update (sem os "pos")
    alt migração ok
        Job-->>Argo: Succeeded
        Argo->>App: aplica a versão nova
        Argo->>Job: Job exemplo-api-banco-pos (PostSync): update só dos "pos"
    else migração falhou
        Job-->>Argo: Failed
        Argo-->>Argo: sincronização para; App continua na versão antiga
    end
```

O que o `banco.sh` faz:

1. Sobe um **registry local** (`localhost:5001`) na rede do kind. O `kind.yaml` liga o
   `/etc/containerd/certs.d` no nó para ele achar o registry; um cluster criado antes disso
   precisa ser recriado (`./down.sh` e `./up.sh`).
2. Cria o namespace `exemplo-banco-dev` com o Postgres, uma senha aleatória e o Secret
   `exemplo-api-banco` (`url`, `usuario`, `senha`). Nada disso vai para o git.
3. Constrói `hermes-liquibase` (de `images/hermes-liquibase`) e a imagem de migração `0.1.0`, e
   empurra as duas para o registry local.
4. Cria a Application `exemplo-banco-dev`, que lê o overlay **deste repositório** (o hermes-engine)
   no branch `HERMES_REVISION` (padrão `main`), e troca os dois digests do overlay pelos que
   acabou de construir, como faria um PR de promoção. Ela tem `retry: {limit: 0}`: sem isso, o
   Argo CD 3 repete a sincronização falha 5 vezes e o Job do banco roda em cada uma.

```bash
cd examples/cluster-local
./up.sh                      # se o cluster ainda não existe
./banco.sh                   # versão 0.1.0: Job PreSync ok, app sobe, Job pos carrega
./banco.sh quebrar [versão]  # padrão 0.2.0: um changeSet que falha + imagem nova do app
./banco.sh consertar [versão] # padrão 0.3.0: sem o changeSet quebrado, volta a Synced
./banco.sh estado            # Application, Jobs, imagem do app e o DATABASECHANGELOG
./banco.sh apagar            # apaga a Application, o namespace e o registry local
```

O que conferir em cada passo:

| Passo | Application | Imagem do app | `DATABASECHANGELOG` |
|---|---|---|---|
| `./banco.sh` | `Synced` / `Healthy`, operação `Succeeded` | `nginx-unprivileged` 1.29 | tag `0.1.0`, changeSets 1 e 2, e o 3 (`pos`) |
| `./banco.sh quebrar` | `OutOfSync`, operação `Failed` ("one or more synchronization tasks completed unsuccessfully"), Job `exemplo-api-banco` em `Failed` | **continua a 1.29** | a tag `0.2.0` marca a última linha; o changeSet quebrado não entra |
| `./banco.sh consertar` | volta a `Succeeded` | 1.30 | nada novo: o PreSync diz "nada pendente" e não marca tag (a do `0.2.0` fica; ele não aplicou nada) |

O log do Job termina com o resumo:

```bash
kubectl --context kind-hermes -n exemplo-banco-dev logs job/exemplo-api-banco | grep hermes-banco:
```

Para testar um branch do engine antes do merge: `HERMES_REVISION=<branch> ./banco.sh` (o branch
precisa estar no GitHub, que é de onde o Argo CD lê).

## Desligar

```bash
./down.sh
```

Apaga o cluster inteiro (Argo CD, ambientes e o Secret com o token). O registry local do
`banco.sh` é um contêiner à parte: `./banco.sh apagar` antes, ou `podman rm -f hermes-registry`.

## Problemas comuns

| Sintoma | Causa provável |
|---|---|
| Pod em `ImagePullBackOff` | Imagem privada sem `GHCR_TOKEN`, ou token sem leitura de pacotes. Rode de novo com o token. |
| Pod em `CreateContainerConfigError`: "runAsNonRoot and image has non-numeric user" | O manifest exige usuário comum (`runAsNonRoot`) e a imagem declara o usuário por nome (`USER app`), que o Kubernetes não consegue conferir. Conserto no repo do produto: `USER $APP_UID` (1654 nas imagens .NET da Microsoft) no Dockerfile, ou `runAsUser: 1654` no `securityContext` do Deployment. |
| Pod cai com "inotify instances has been reached" / "too many open files" | Limite de inotify baixo na sua máquina; veja os pré-requisitos. |
| `kind create cluster` falha com erro de cgroup | O podman sem root não tem delegação de `cpu`/`memory`/`pids` para o seu usuário. |
| DPL001 no Hermes: implantação não confirmada | Sem `CD_APP_*` no `up.sh`, App do CD sem Deployments: write ou não instalada no repo, ou a Application não sincronizou (veja `./status.sh`). |
| Application `Unknown` / erro de repositório | Repo privado ou URL errada: o Argo CD daqui só lê repositórios públicos. |
