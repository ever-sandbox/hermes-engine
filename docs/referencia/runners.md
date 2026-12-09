# Runners auto-hospedados (Kubernetes / ARC)

O Hermes roda em qualquer runner do GitHub Actions que tenha `git`, `bash` e um engine de
contêiner para o Dagger. Esta página mostra como usar runners auto-hospedados num cluster
Kubernetes (ex.: AKS) com o [Actions Runner Controller](https://github.com/actions/actions-runner-controller)
(ARC, *runner scale sets*), numa org que desliga os runners hospedados pelo GitHub.

## Como o runner chega aos jobs do Hermes

```mermaid
flowchart LR
  A["hermes-org.yml<br/>runner: meu-runner-aks"] -->|hermes setup org| B["variável da org<br/>HERMES_RUNNER"]
  B --> C["runs-on de todos os jobs<br/>dos workflows do Hermes"]
  D["variável do repo<br/>HERMES_RUNNER (opcional)"] -->|sobrescreve| C
```

1. **Org.** No `hermes-org.yml` do `.github`, `runner:` recebe o nome do *runner scale set* (é
   o label que o `runs-on` usa no ARC). Padrão: `ubuntu-latest`.

   ```yaml
   runner: meu-runner-aks
   ```

   O `hermes setup org` (ou o workflow `hermes-org-setup` do `.github`) grava o valor na
   variável de org `HERMES_RUNNER`.
2. **Jobs.** Todo job dos workflows reutilizáveis (`ci`, `promote`, `rollback`, `quebra-vidro`,
   `novo-repo`, `org-setup`, `org-simular`) e os workflows do engine que rodam na org (`release`,
   `hermes-liquibase`) usam `runs-on: ${{ vars.HERMES_RUNNER || 'ubuntu-latest' }}`. Nenhum job
   de produto fixa `ubuntu-latest` (teste em `tests/unit/test_workflows.py`).
3. **Repo (opcional).** Variável de repositório com o mesmo nome sobrescreve a da org (regra do
   GitHub): um repositório pode criar `HERMES_RUNNER` próprio (ex.: um scale set maior). É o padrão
   org → repo do Hermes. Não existe runner por target: o monorepo inteiro usa o mesmo.
4. **Jobs leves (opcional).** Os jobs `Relatório`, `Comentário` e `Hermes CI` não rodam Dagger
   nem código do PR. Com a variável `HERMES_RUNNER_LEVE` (org ou repo), eles vão para outro
   runner (ex.: `ubuntu-latest`, se a org permitir, ou um scale set pequeno sem dind); sem ela,
   seguem o `HERMES_RUNNER`.

Os workflows do próprio engine que não chegam aos produtos (`self-ci`, `e2e`) ficam em
`ubuntu-latest`. Se a org que hospeda o engine não tiver runners hospedados, troque o `runs-on`
deles pelo label do scale set.

### Acesso do runner group

O scale set fica num *runner group*. Nas configurações do grupo (org ou enterprise):

- **Repositórios:** o grupo precisa dar acesso aos repositórios de produto, ao `.github` e ao
  `hermes-engine` (ou "todos os repositórios").
- **Workflows selecionados:** se o grupo restringe os workflows, os jobs do Hermes são definidos
  nos workflows reutilizáveis do engine, então é o caminho deles que precisa estar na lista, por
  exemplo `NOVA_ORG/hermes-engine/.github/workflows/*@refs/tags/hermes/*` (confira na documentação
  do GitHub o formato aceito; sem curinga, liste cada arquivo com a tag da versão). Os workflows
  do `.github` que têm jobs próprios (ex.: `hermes-bump`, `hermes-governanca`) também entram.
- Grupo da org não atende workflow de outra org: se o engine estiver em outra org, use um grupo
  da enterprise.

## Engine de contêiner do Dagger

Os gates, o build, a assinatura e a entrega rodam no [Dagger](https://dagger.io) (versão fixada
no `pyproject.toml`: `dagger-io==0.21.9`, que baixa o CLI `0.21.9`). O Dagger precisa de um
engine. Há dois jeitos no ARC:

| Modo | Como | Cache |
|---|---|---|
| **`containerMode: dind`** | O pod do runner ganha um sidecar Docker-in-Docker; o CLI do Dagger sobe o engine (`registry.dagger.io/engine:v0.21.9`) nele. | Some com o pod (runners efêmeros): cada job baixa as imagens de novo. |
| **Engine externo** | Um engine do Dagger compartilhado no cluster; a variável `HERMES_DAGGER_HOST` aponta para ele. | Persistente (volume do engine): imagens e caches (`hermes-m2`, `hermes-nuget`, `hermes-trivy`...) ficam entre jobs. |

O `containerMode: kubernetes` do ARC **não serve**: ele não tem Docker no pod e o Dagger não
consegue subir o engine.

### `HERMES_DAGGER_HOST`

Variável de org (ou de repo, que sobrescreve). Os workflows reutilizáveis repassam
`HERMES_DAGGER_HOST: ${{ vars.HERMES_DAGGER_HOST }}`, e o `hermes`, antes de abrir a sessão do
Dagger, copia o valor para `_EXPERIMENTAL_DAGGER_RUNNER_HOST` (a variável que o CLI do Dagger
lê). Vazia, nada muda: o CLI sobe o engine no runner. Exemplos:

| Valor | Quando |
|---|---|
| `tcp://dagger-engine.dagger.svc.cluster.local:8080` | Engine como Deployment/StatefulSet ouvindo em TCP, atrás de um Service. Sem autenticação: limite com NetworkPolicy ao namespace dos runners. |
| `kube-pod://dagger-engine-0?namespace=dagger` | Engine num pod; o runner precisa de `kubectl` e de permissão de `pods/exec` nesse namespace. |
| `unix:///run/dagger/engine.sock` | Engine num DaemonSet com o socket montado no pod do runner (hostPath). |

A versão do engine externo precisa ser a mesma do CLI (`0.21.9` hoje). Quando um bump do Hermes
trocar o `dagger-io`, atualize o engine junto (o CHANGELOG avisa).

## Requisitos do runner

- **Imagem:** `git`, `bash`, `tar`/`gzip` e, no modo dind, o CLI `docker` (a imagem padrão
  `ghcr.io/actions/actions-runner` já tem). O `uv` e o Python vêm do `astral-sh/setup-uv` em cada
  job; não precisa instalar.
- **Runners efêmeros:** funcionam (é o padrão do ARC). O Hermes não guarda estado no runner.
- **Recursos (ponto de partida):** runner com 2 vCPU e 4 GiB; no modo dind, o sidecar com 2 a 4
  vCPU, 8 GiB e 30 a 50 GiB de disco (as imagens de SDK e de scanners somam alguns GB). Com engine
  externo, o pod do runner fica pequeno e o engine leva a CPU, a memória e o volume (50 a 100 GiB).
- **Cache:** com dind efêmero não há cache entre jobs. Para PRs rápidos, prefira o engine externo
  ou um *pull-through cache* de registry (o engine do Dagger aceita mirrors no `engine.toml`).
- **Concorrência:** cada PR abre até um job por gate em paralelo; dimensione `maxRunners`.

### Saída de rede (egress)

| Destino | Para quê |
|---|---|
| `github.com`, `api.github.com`, `*.actions.githubusercontent.com`, `codeload.github.com`, `objects.githubusercontent.com`, `raw.githubusercontent.com` | Actions, checkout, API, downloads do `uv`/Python (Releases), esquemas do `kubeconform` |
| `ghcr.io`, `pkg-containers.githubusercontent.com` (ou o registry da org) | imagens dos targets, `hermes-liquibase`, ferramentas no GHCR |
| `pypi.org`, `files.pythonhosted.org`, `astral.sh` | dependências do engine (`uvx`) |
| `dl.dagger.io`, `registry.dagger.io` | CLI e engine do Dagger (o engine só no modo dind) |
| Docker Hub (`registry-1.docker.io`, `auth.docker.io`, `production.cloudflare.docker.com`), `mcr.microsoft.com`, `registry.k8s.io`, `gcr.io`, `mirror.gcr.io` | imagens das ferramentas (tabela abaixo) e bases dos Dockerfiles |
| `semgrep.dev` | regras do SAST (`p/default`) |
| `mirror.gcr.io`, `ghcr.io` | banco de vulnerabilidades do Trivy |
| `fulcio.sigstore.dev`, `rekor.sigstore.dev`, `tuf-repo-cdn.sigstore.dev` | assinatura keyless (cosign) |
| Repositórios de pacotes do produto (`repo.maven.apache.org`, `services.gradle.org`, `registry.npmjs.org`, `api.nuget.org` ou os espelhos internos) | testes e build |
| Webhook do Teams | avisos, se configurados |

Com engine externo, quem baixa as imagens é o engine: o egress de imagens vale para o pod dele.

### Imagens que o engine baixa

| Imagem | Onde |
|---|---|
| `registry.dagger.io/engine:v0.21.9` | engine do Dagger (modo dind) |
| `zricethezav/gitleaks:v8.21.2` | segredos |
| `semgrep/semgrep:1.95.0` | SAST |
| `aquasec/trivy:0.58.1` | vulnerabilidades e licenças |
| `anchore/syft:v1.18.1` | SBOM |
| `mcr.microsoft.com/dotnet/sdk:8.0`, `maven:3.9-eclipse-temurin-21`, `gradle:8-jdk21`, `node:22-bookworm-slim` | testes por stack |
| `openpolicyagent/opa` (por digest, 1.23.0-static) | políticas |
| `registry.k8s.io/kustomize/kustomize:v5.8.3`, `ghcr.io/yannh/kubeconform:v0.7.0` | validação dos manifestos |
| `ghcr.io/sigstore/cosign/cosign:v2.4.1` | assinatura |
| `gcr.io/go-containerregistry/crane:v0.22.1` | promoção por digest |
| `curlimages/curl:8.11.1` | smoke |
| `docker.io/liquibase/liquibase:5.0.4` (por digest) | base do `hermes-liquibase` (workflow do engine, com Docker Buildx: precisa de dind) |

Mais as imagens base dos Dockerfiles dos produtos e a `banco.imagem_base` das migrações.

## Exemplo: scale set com dind

`values.yaml` do chart `gha-runner-scale-set` (nomes de exemplo):

```yaml
githubConfigUrl: https://github.com/NOVA_ORG
githubConfigSecret: arc-github-app      # Secret com a GitHub App do ARC
runnerScaleSetName: meu-runner-aks      # = runner: no hermes-org.yml
runnerGroup: hermes
minRunners: 0
maxRunners: 20
containerMode:
  type: dind
template:
  spec:
    containers:
      - name: runner
        image: ghcr.io/actions/actions-runner:latest
        command: ["/home/runner/run.sh"]
        resources:
          requests: { cpu: "1", memory: 2Gi }
          limits: { cpu: "2", memory: 4Gi }
```

Com `containerMode.type: dind`, o chart cria o init container, o sidecar `dind` (privilegiado) e
o `DOCKER_HOST` do runner. Para dar CPU, memória e disco ao sidecar (as imagens ficam nele), use a
forma expandida do dind da documentação do ARC (sem `containerMode`, com os containers
`init-dind-externals`, `runner` e `dind` escritos no `template`) e ponha ali os recursos da seção
acima. Confira os valores na versão do chart que você usa.

## Exemplo: engine do Dagger externo

1. Um engine do Dagger no cluster, com volume persistente, na versão do CLI (`v0.21.9`). Exemplo
   com o chart oficial do Dagger (DaemonSet com cache no nó):

   ```sh
   helm upgrade --install dagger oci://registry.dagger.io/dagger-helm \
     --namespace dagger --create-namespace --version 0.21.9
   ```

   (Confira no chart como fixar a imagem `registry.dagger.io/engine:v0.21.9`; com o DaemonSet, o
   valor de `HERMES_DAGGER_HOST` costuma ser `kube-pod://<pod do nó>` ou o socket montado.)

   Ou um StatefulSet com `--addr tcp://0.0.0.0:8080`, um PVC em `/var/lib/dagger` e um Service
   `dagger-engine` no namespace `dagger`. O engine roda privilegiado: isole o namespace.
2. Variável de org `HERMES_DAGGER_HOST` (ex.:
   `tcp://dagger-engine.dagger.svc.cluster.local:8080`).
3. O scale set não precisa de dind:

```yaml
githubConfigUrl: https://github.com/NOVA_ORG
githubConfigSecret: arc-github-app
runnerScaleSetName: meu-runner-aks
runnerGroup: hermes
minRunners: 0
maxRunners: 20
template:
  spec:
    containers:
      - name: runner
        image: ghcr.io/actions/actions-runner:latest
        command: ["/home/runner/run.sh"]
        resources:
          requests: { cpu: "1", memory: 2Gi }
          limits: { cpu: "2", memory: 4Gi }
```

Sem `containerMode` não há Docker no pod: o workflow `hermes-liquibase` do engine (Docker
Buildx) precisa de um scale set com dind. Com `kube-pod://`, adicione `kubectl` à imagem do
runner e uma ServiceAccount com `pods/exec` no namespace do engine.

## Checklist do admin da org

1. Instalar o ARC e um scale set (dind ou engine externo) num runner group com acesso aos
   repositórios de produto, ao `.github` e ao `hermes-engine`; liberar os workflows do engine se
   o grupo restringir workflows.
2. `runner: <nome do scale set>` no `hermes-org.yml` e `hermes setup org` (grava `HERMES_RUNNER`).
3. Engine externo: variável de org `HERMES_DAGGER_HOST`.
4. Opcional: `HERMES_RUNNER_LEVE` para os jobs leves; `HERMES_RUNNER` no repo para exceções.
5. Liberar o egress da tabela acima (ou espelhos internos).
6. Abrir um PR de teste num repositório e conferir que todos os jobs pegaram o runner.
