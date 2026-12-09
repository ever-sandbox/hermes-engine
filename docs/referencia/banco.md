# Migrações de banco: imagem `hermes-liquibase` e componente `liquibase`

O Argo CD roda o Liquibase num **Job antes da aplicação subir** (ADR 0037). Esta página explica
as duas peças que o Hermes entrega para isso:

- a imagem **`hermes-liquibase`** (`images/hermes-liquibase/`): Liquibase, driver JDBC e o
  wrapper `hermes-banco`;
- o componente Kustomize **`liquibase`** (`components/liquibase/`): os Jobs `PreSync` e
  `PostSync` que o overlay do target inclui.

> **Estado.** Desde a v0.42.0, o engine constrói, assina e promove a imagem de migração de
> cada target junto com a da aplicação: veja [Build e promoção](#build-e-promocao-da-imagem-de-migracao).

```
imagem de migração do target        overlay do ambiente              cluster (Argo CD)
FROM hermes-liquibase         ───▶  images: app@sha256 + banco@sha256  ───▶  PreSync: <target>-banco
+ infra/database/liquibase/<t>/     + componente liquibase                   ok → aplicação nova
                                                                             falhou → nada muda
                                                                       PostSync: <target>-banco-pos
```

## A imagem `hermes-liquibase`

| O quê | Valor |
|---|---|
| Onde | `ghcr.io/<org>/hermes-liquibase:<versão do engine>` (e `:sha-<sha7>`), assinada com cosign |
| Base | `liquibase/liquibase` 5.0.4, fixada por digest |
| Drivers | PostgreSQL (42.7.15, conferido por sha256). Oracle e SQL Server: veja [Outros bancos](#outros-bancos) |
| Usuário | UID 1001 (funciona com `runAsNonRoot` e sistema de arquivos só de leitura, com `/tmp` gravável) |
| Entrada | `hermes-banco` (o wrapper) |
| Raiz de busca | `/workspace` (= a raiz do repositório) |

Quem publica é o workflow `hermes-liquibase.yml`, a cada tag `hermes/vX.Y.Z` do engine. Em PR
que muda `images/hermes-liquibase/`, ele só constrói.

**Acesso ao pacote.** O GHCR cria o pacote `hermes-liquibase` como privado, e o build de cada
repositório baixa a base com o `GITHUB_TOKEN` dele. Depois da primeira publicação, torne o pacote
público ou, em *Package settings → Manage Actions access*, dê leitura aos repositórios que usam
banco. Sem isso, o build da imagem de migração falha com `403 Forbidden` (**BLD001**). O cluster
puxa `<repositório>/<target>-banco` com o mesmo acesso que já usa para a imagem da aplicação (cada imagem é um pacote do GHCR, com acesso próprio: ADR 0039).

**Org nova.** O pacote só existe no GHCR da org depois da primeira tag `hermes/vX.Y.Z` publicada
no `hermes-engine` dela (o workflow `hermes-liquibase.yml` publica em
`ghcr.io/<dono do engine>/hermes-liquibase`). Até lá, ou se o cluster não alcança o GHCR, defina
`banco.imagem_base` no `hermes-org.yml` com um espelho: vale para todos os repositórios, e o
`hermes novo` passa a escrever esse valor no `hermes.yml` do repositório criado.

### O que o wrapper faz

```
validate → status → plano:   update-sql (mostra o SQL; não muda o banco)
                    aplicar: tag <versão> (se ainda não existe) → update
```

No fim, linhas `hermes-banco:` com o resumo. Um Job que deu certo:

```
hermes-banco: modo aplicar; changelog infra/database/liquibase/loja-api/changelog-master.xml; contextos 'dev'; labels '!pos'; versão '1.4.0'.
hermes-banco: 2 changeSet(s) pendente(s).
hermes-banco: banco marcado com a tag '1.4.0' (estado antes desta versão; desfazer = rollback-to-tag 1.4.0).
hermes-banco: OK: 2 changeSet(s) aplicado(s) em 6s.
```

Um que falhou:

```
hermes-banco: FALHOU no changeSet infra/database/liquibase/loja-api/changes/003.sql::4::ana, após 4s.
hermes-banco: changeSets aplicados antes da falha: 1 (cada changeSet é uma transação).
hermes-banco: motivo: ERROR: relation "tabela_que_nao_existe" does not exist
hermes-banco: a sincronização do Argo CD para aqui: a versão nova da aplicação não sobe.
```

### Variáveis

| Variável | De onde vem | O quê |
|---|---|---|
| `HERMES_BANCO_MODO` | componente (`modo`) | `aplicar` (padrão) ou `plano` |
| `HERMES_BANCO_CHANGELOG` | imagem de migração | changelog relativo à raiz do repositório |
| `HERMES_VERSAO` | imagem de migração | versão do target; vira a tag do Liquibase (obrigatória em `aplicar`) |
| `HERMES_BANCO_CONTEXTOS` | componente (`contextos`) | `--context-filter`; vazio = todos |
| `HERMES_BANCO_LABELS` | componente | `!pos` no PreSync, `pos` no PostSync |
| `HERMES_BANCO_URL`, `HERMES_BANCO_USUARIO`, `HERMES_BANCO_SENHA` | Secret `<target>-banco` | URL JDBC e usuário de migração (com DDL), nunca em argumento de comando |

Códigos de saída: `0` ok, `1` a migração falhou, `2` configuração inválida.

### A tag de versão

Antes do `update`, o wrapper marca o banco com a tag da versão. A tag `1.4.0` marca **como o
banco estava antes da 1.4.0**: desfazer o que a 1.4.0 aplicou é
`liquibase rollback-to-tag 1.4.0`, num PR de hotfix (ADR 0020).

Só marca quando há changeSet a aplicar e a tag ainda não existe. O `tag` do Liquibase escreve na
última linha do `DATABASECHANGELOG`: numa versão sem changeSet novo, essa linha é a mesma da
versão anterior, e a tag nova apagaria a anterior. Por isso, sincronizar de novo a mesma versão,
ou subir uma versão sem migração, não marca nada. Uma versão cujo PreSync falhou sem aplicar
nada tem a tag trocada pela da versão seguinte (não há o que desfazer dela).

### Modo `plano`

Roda `validate`, `status` e `update-sql`: o log do Job mostra o SQL que `aplicar` rodaria. Não
cria nem altera tabelas da aplicação. O Liquibase cria as tabelas de controle
(`DATABASECHANGELOG` e `DATABASECHANGELOGLOCK`) se elas ainda não existem.

É o primeiro passo da adoção: o log precisa listar **só os changeSets novos**. Se listar o que já
foi aplicado à mão, o caminho dos arquivos não bate com o histórico do banco.

### Mesmo caminho do repositório

O Liquibase identifica um changeSet por `id` + `author` + **caminho do arquivo**. A imagem de
migração copia a pasta do target para `/workspace/infra/database/liquibase/<target>/` e o
wrapper usa `/workspace` como raiz: o caminho gravado é `infra/database/liquibase/<target>/...`,
o mesmo de quem roda o Liquibase à mão na raiz do repositório.

## A imagem de migração do target

`FROM hermes-liquibase` mais a pasta do target. O changelog e a versão ficam **dentro da
imagem**: a promoção só troca o digest, e o SQL de prod é o mesmo que rodou em dev.

```dockerfile
FROM ghcr.io/<org>/hermes-liquibase:<versão do engine>@sha256:<digest>
ENV HERMES_BANCO_CHANGELOG=infra/database/liquibase/loja-api/changelog-master.xml \
    HERMES_VERSAO=1.4.0
COPY infra/database/liquibase/loja-api/ /workspace/infra/database/liquibase/loja-api/
```

Nome da imagem: `<registry>/<repositório>/<target>-banco` (por exemplo
`ghcr.io/acme/loja/loja-api-banco`, ADR 0039; até a v0.43, `<registry>/<target>-banco`).

## Build e promoção da imagem de migração

O engine constrói, assina e promove a imagem de migração de cada target junto com a da
aplicação (ADR 0037, desde a v0.42.0).

**Quem tem imagem de migração.** Target implantável (com `Dockerfile`) que tem a pasta
`infra/database/liquibase/<target>/` e `banco.modo` diferente de `desligado`. A base vem de
`banco.imagem_base`:

```yaml
# hermes-org.yml (vale para todos os repositórios) ou hermes.yml (sobrescreve a org)
banco:
  imagem_base: ghcr.io/acme/hermes-liquibase:0.42.0   # ou um espelho que o cluster alcança
```

Sem `imagem_base`, o PR avisa com **DB006** e nada de banco é construído ou promovido.

No PR que **liga** o banco (acrescenta `banco.imagem_base` ao `hermes.yml`), o DB006 ainda
aparece e o build do PR não constrói a imagem de migração: no PR, o Hermes lê o `hermes.yml` da
branch base, que ainda não tem o bloco (o PR não muda as próprias regras). É esperado. A imagem
de migração é construída no push desse merge na `main` (a partir da v0.42.1, que lê o
`hermes.yml` do próprio commit no push); o primeiro PR seguinte que mexe no target já constrói
a imagem também no PR.

**O que o build faz.** O equivalente a este Dockerfile, montado no Dagger (só a pasta do target
é enviada; a versão faz parte do conteúdo, então outra versão é outro digest):

```dockerfile
FROM <banco.imagem_base>
ENV HERMES_BANCO_CHANGELOG=<changelog do target> \
    HERMES_VERSAO=<versão do target>
COPY infra/database/liquibase/<target>/ /workspace/infra/database/liquibase/<target>/
```

| Evento | O que acontece |
|---|---|
| PR, fila de merge | só build, no job `build`; falha é **BLD001** com o Dockerfile acima para reproduzir |
| push na `main` | build, push em `<registry>/<repositório>/<target>-banco:sha-<commit>` e assinatura (cosign keyless, como a aplicação); vai no relatório como `kind: migration` |

A imagem de migração é sempre construída na execução, mesmo quando a da aplicação vem do cache
(ADR 0029), e por isso sempre assinada de novo. A credencial do registry só vai para baixar a
base se ela estiver no registry da org.

**Mudar só a migração é versão nova.** A pasta do target entra no hash de conteúdo e na versão
(sobe pelo menos PATCH) e seleciona o target no plano.

**Promoção.** O overlay de cada ambiente tem as duas entradas em `images:`, ambas por digest:

```yaml
images:
  - name: ghcr.io/acme/loja/loja-api
    digest: sha256:aaaa...
  - name: ghcr.io/acme/loja/loja-api-banco
    digest: sha256:bbbb...
```

- O primeiro build com banco **cria** a entrada `<target>-banco` no primeiro ambiente; as
  promoções seguintes copiam os dois digests. Um ambiente com a mesma aplicação e outra migração
  é diferente: a promoção leva a migração nova.
- A candidata (`infra/releases/candidata-<N>.yaml`), o registro de hotfix e o
  `hermes-origem.yaml` guardam a imagem de migração em `banco: {imagem, digest}`. Arquivos
  antigos, sem `banco`, continuam válidos.
- Em produção, o digest da imagem de migração também precisa estar na candidata aceita (ou no
  hotfix), senão **REL002**; e, como toda imagem de overlay, precisa da assinatura do engine
  (**SIG002**).
- **Rollback** volta os dois digests para os da revisão escolhida. O banco **não** volta: a
  migração antiga roda `update` num banco que já tem os changeSets dela, e o Liquibase não faz
  nada. Desfazer o banco é `rollback-to-tag`, num PR de hotfix.

**Overlay de produção antes do primeiro digest.** Com o componente `liquibase` e sem a entrada
em `images:`, o render roda `<target>-banco` sem digest e reprova com **CFG011**. Inclua o
componente em produção depois que a promoção trouxer o digest (a entrada chega mesmo sem o
componente). O merge que inclui o componente já roda o Job: o marcador `<target>-banco-versao`
é um recurso novo, a Application fica `OutOfSync` e a sincronização roda o PreSync (veja
"O marcador", em [O componente `liquibase`](#o-componente-liquibase)). Se a aplicação mudar antes de a promoção trazer
o digest de `<target>-banco`, o PreSync roda sem imagem (`ImagePullBackOff`) até o prazo, e a
aplicação antiga continua no ar.

## O componente `liquibase`

Cria dois Jobs por target e um marcador:

| Recurso | Hook do Argo CD | ChangeSets | Se falhar |
|---|---|---|---|
| Job `<target>-banco` | `PreSync` | sem o label `pos` | a sincronização para; a versão antiga da aplicação continua no ar |
| Job `<target>-banco-pos` | `PostSync` (depois da aplicação saudável) | com o label `pos` | a sincronização fica como falha; a aplicação nova já está no ar |
| PodTemplate `<target>-banco-versao` | nenhum (recurso acompanhado) | — | — |

Os dois têm `hook-delete-policy: BeforeHookCreation` (o Job anterior só some quando a próxima
sincronização cria o novo, então o log fica para ver), `backoffLimit: 0` (não tenta de novo
sozinho) e `activeDeadlineSeconds: 900` (15 min).

O Argo CD roda os hooks **em toda sincronização**, inclusive a do `selfHeal`. Não tem problema:
o Liquibase pula o que já foi aplicado.

### Prazo da confirmação da implantação (DPL001)

Com `implantacao.confirmar` (ADR 0031), o Hermes espera o `success` do CD por `prazo_minutos`
(padrão 15) contados do merge. Com o Liquibase, o Job `PostSync` só roda depois que a aplicação
fica saudável, e o Argo CD segura a sincronização em `Running` até lá. Se o pod novo não sobe
(imagem que não roda, `CreateContainerConfigError`), a falha só aparece quando o rollout estoura o
`progressDeadlineSeconds` do Deployment. Com o padrão do Kubernetes (600 s), isso levou cerca de
11 min depois do merge no ciclo real, perto demais do prazo de 15.

Por isso o `Deployment` que o `hermes init` e o `hermes novo` geram vem com
`progressDeadlineSeconds: 300`: a falha chega em uns 6 min e o DPL001 mostra o `failure` do CD em
vez de prazo esgotado. Em repositório que já existe, faça o mesmo no `base/deployment.yaml` (ou,
se o rollout precisa mesmo de mais tempo, suba `prazo_minutos` para 20 no `hermes.yml`). O
`prazo_minutos` padrão não muda: sem banco, 15 min sobram. O Job `PreSync` sem imagem
(`ImagePullBackOff`) não tem esse atalho: ele para em `activeDeadlineSeconds` (15 min), e o
DPL001 sai por prazo esgotado.

### O marcador `<target>-banco-versao`

O Argo CD só sincroniza (e só roda os hooks) quando um recurso **acompanhado** muda, e hook não
é acompanhado. Sem mais nada, dois casos ficariam `Synced` sem rodar a migração:

- a promoção que só troca o digest de `<target>-banco`, com a aplicação igual (por exemplo, o
  build de um revert que reaproveita a imagem da aplicação do cache);
- o PR que inclui o componente num overlay (só acrescenta hooks).

Por isso o componente traz um `PodTemplate` com a imagem de migração. O `images:` do overlay
grava nele o mesmo digest dos Jobs: digest novo (ou o marcador novo, ao incluir o componente)
deixa a Application `OutOfSync`, e a sincronização roda o PreSync e o PostSync. `PodTemplate` é
inerte: nenhum controlador cria pod a partir dele, e a aplicação não reinicia. Nada muda na
promoção, na candidata, no hotfix nem no rollback: todos já regravam o digest em `images:`.

**Cópia antiga do componente.** O marcador chegou depois da primeira versão do componente.
Repositório com a cópia sem `versao.yaml` recebe o aviso **DB007** quando o render de produção
muda: copie de novo `components/liquibase/` do engine para
`infra/kubernetes/components/liquibase/`. Enquanto isso, depois de uma promoção que só troca a
migração, sincronize a Application à mão.

**Desligue a nova tentativa automática na Application.** Sem `syncPolicy.retry`, o Argo CD 3
tenta uma sincronização falha mais 5 vezes (com espera crescente), e o Job do banco roda de novo
em cada uma: alguns minutos de falhas repetidas antes de a operação ficar `Failed`. Migração
que falhou espera um PR, não outra tentativa:

```yaml
syncPolicy:
  automated: {prune: true, selfHeal: true}
  retry: {limit: 0}
```

No ApplicationSet, isso vai no `template.spec.syncPolicy` de todas as Applications.

**Uma falha volta a cada commit na `main`.** O `retry.limit: 0` vale para a mesma revisão. Com
a Application `OutOfSync` (porque a sincronização falhou), cada commit novo na `main`, de
qualquer PR, é uma revisão nova: o `automated` sincroniza de novo, o PreSync falho roda outra vez
e segura a Application até o prazo do Job (15 min) a cada commit. A aplicação antiga continua no
ar o tempo todo, mas a falha se repete até a correção chegar ao ambiente. O que fazer:

- corrija para a frente ou reverta logo (um PR `revert:` do changeSet, que passa pela promoção
  de dev como qualquer outro);
- em dev, onde a `main` anda mais, use um prazo menor no overlay (o patch de `activeDeadlineSeconds`
  de [Outro prazo](#no-overlay-do-target), por exemplo 300 s): cada repetição segura menos;
- não pause a Application para "esperar": a promoção com a correção também não entraria.

### No overlay do target

O componente fica versionado no repositório do produto, em
`infra/kubernetes/components/liquibase/` (uma cópia de `components/liquibase/` do engine, na
versão do engine que o repositório usa). Cada overlay que roda migração inclui o componente e um
ConfigMap `hermes-banco`:

```yaml
# infra/kubernetes/kustomize/loja-api/overlays/dev/kustomization.yaml
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
  - ../../base
  - banco.yaml
components:
  - ../../../../components/liquibase
images:
  - name: ghcr.io/acme/loja/loja-api
    digest: sha256:aaaa...
  - name: ghcr.io/acme/loja/loja-api-banco
    digest: sha256:bbbb...
```

```yaml
# infra/kubernetes/kustomize/loja-api/overlays/dev/banco.yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: hermes-banco
  annotations:
    config.kubernetes.io/local-config: "true"   # não vai para o cluster
data:
  target: loja-api                    # Jobs loja-api-banco(-pos) e Secret loja-api-banco
  imagem: ghcr.io/acme/loja/loja-api-banco # sem tag nem digest
  contextos: dev                      # --context-filter deste ambiente
  modo: aplicar                       # aplicar | plano
```

Por que assim: o componente troca o nome da imagem (`imagem`) **antes** do `images:` do overlay.
Então a imagem de migração aparece em `images:` exatamente como a da aplicação (nome + digest), e
a promoção regrava as duas do mesmo jeito. Num `banco.yaml` de antes da v0.44
(`imagem: <registry>/<target>-banco`), a promoção mantém esse nome em `name` e grava a imagem
nova em `newName` (ADR 0039).

**Outro prazo.** Para trocar os 15 min, um patch no overlay:

```yaml
patches:
  - target: {kind: Job, labelSelector: hermes/banco}
    patch: |
      - {op: replace, path: /spec/activeDeadlineSeconds, value: 1800}
```

### O Secret `<target>-banco`

Criado no cluster (à mão, pelo External Secrets ou pelo Vault), **nunca** no git nem no Actions:

| Chave | Exemplo |
|---|---|
| `url` | `jdbc:postgresql://banco.interno:5432/loja` |
| `usuario` | usuário de migração (com DDL), separado do usuário da aplicação |
| `senha` | — |

Sem o Secret, o pod do Job não sobe (`CreateContainerConfigError`) e a sincronização falha
quando o prazo acaba.

## Outros bancos

A imagem traz só o driver do PostgreSQL. Para Oracle ou SQL Server, a org publica uma imagem
derivada, com o driver do Maven Central conferido por sha256, e usa ela no `FROM` das imagens de
migração:

```dockerfile
FROM ghcr.io/<org>/hermes-liquibase:<versão>@sha256:<digest>
USER root
# Oracle: com.oracle.database.jdbc:ojdbc11 — URL jdbc:oracle:thin:@//host:1521/SERVICO
ARG OJDBC_URL=https://repo1.maven.org/maven2/com/oracle/database/jdbc/ojdbc11/<v>/ojdbc11-<v>.jar
ARG OJDBC_SHA256=<sha256 do jar>
RUN curl -fsSL -o /liquibase/lib/ojdbc11.jar "$OJDBC_URL" \
    && echo "$OJDBC_SHA256  /liquibase/lib/ojdbc11.jar" | sha256sum -c - \
    && chmod 0644 /liquibase/lib/ojdbc11.jar
# SQL Server: com.microsoft.sqlserver:mssql-jdbc (<v>.jre11) — mesmo padrão, em
# /liquibase/lib/mssql-jdbc.jar; URL jdbc:sqlserver://host:1433;databaseName=loja;encrypt=true
USER 1001:1001
```

Para tirar o sha256: baixe o jar e rode `sha256sum`; confira o `.sha1` que o Maven Central
publica ao lado. Evite `lpm add` na imagem: ele baixa a versão do dia, sem conferência.

## Testar na sua máquina

O cluster local do engine (`examples/cluster-local/`, kind + Argo CD) tem um Postgres e o target `exemplo-api` com o componente: `./banco.sh` sobe,
`./banco.sh quebrar` mostra o PreSync falhando com a aplicação antiga no ar. Veja a seção
"Migrações de banco" do README de `examples/cluster-local`.

Sem cluster, dá para rodar o wrapper direto contra um Postgres em contêiner:

```bash
podman build -t hermes-liquibase:dev images/hermes-liquibase
podman run --rm --network <rede-do-postgres> -v "$PWD:/workspace:ro" \
  -e HERMES_BANCO_MODO=plano \
  -e HERMES_BANCO_CHANGELOG=infra/database/liquibase/<target>/changelog-master.xml \
  -e HERMES_BANCO_URL=jdbc:postgresql://<host>:5432/<banco> \
  -e HERMES_BANCO_USUARIO=<usuario> -e HERMES_BANCO_SENHA=<senha> \
  hermes-liquibase:dev
```
