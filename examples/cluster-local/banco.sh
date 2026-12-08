#!/usr/bin/env bash
# Migrações de banco no cluster local (ADR 0037): Postgres + o target exemplo-api, cuja
# Application do Argo CD roda o Liquibase num Job PreSync antes de subir a aplicação.
# Precisa do cluster do ./up.sh já no ar.
#
# Uso:
#   ./banco.sh            sobe tudo e implanta a versão 0.1.0 (cria a tabela; o Job pos carrega)
#   ./banco.sh quebrar    "promove" a 0.2.0 (ou a versão dada) com um changeSet quebrado e uma imagem nova do app:
#                         o PreSync falha, a sincronização para e o app antigo continua no ar
#   ./banco.sh consertar  "promove" a 0.3.0 (ou a versão dada) sem o changeSet quebrado: tudo volta a Synced
#   ./banco.sh estado     Application, Jobs, pods, imagem do app e o DATABASECHANGELOG
#   ./banco.sh apagar     apaga a Application, o namespace e o registry local
#
# Variáveis (opcionais):
#   CLUSTER_NAME      cluster kind (padrão: hermes)
#   HERMES_ENGINE_URL repositório git do hermes-engine que o Argo CD lê (padrão: o origin)
#   HERMES_REVISION   branch do hermes-engine com o exemplo (padrão: main)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
CLUSTER_NAME="${CLUSTER_NAME:-hermes}"
HERMES_REVISION="${HERMES_REVISION:-main}"
export KIND_EXPERIMENTAL_PROVIDER="${KIND_EXPERIMENTAL_PROVIDER:-podman}"
CTX="kind-${CLUSTER_NAME}"
NODE="${CLUSTER_NAME}-control-plane"
NS="exemplo-banco-dev"
APP="exemplo-banco-dev"
OVERLAY="examples/cluster-local/banco/infra/kubernetes/kustomize/exemplo-api/overlays/dev"

# Registry local na rede do kind: a máquina empurra em localhost:5001, o nó baixa do contêiner.
REGISTRY_NAME="hermes-registry"
REGISTRY_IMAGE="docker.io/library/registry:3.1.3@sha256:29172d09b5bc18e830ee72cb587f969766f6305b479daacab52575e1bbc27469"
REGISTRY="localhost:5001"
POSTGRES_IMAGE="docker.io/library/postgres:17.12-alpine@sha256:cc4e2396139bef278ab10859a6c70354cdf388d845381a01ca0aadce12f104c0"
APP_IMAGE="docker.io/nginxinc/nginx-unprivileged"
APP_V1="sha256:0c79d56aee561a1d81c63f00eee5fb5fe29279560cdc55e91425133104c7fbe6"   # 1.29-alpine
APP_V2="sha256:f5116ed4606f3eb015dd4a8e28cb9b351476dc0ad4bc6e9f93b19cec130cdf03"   # 1.30-alpine

ENGINE="$KIND_EXPERIMENTAL_PROVIDER"      # podman ou docker
k() { kubectl --context "$CTX" "$@"; }
log() { printf '\n==> %s\n' "$*"; }
push_flags() { [ "$ENGINE" = podman ] && echo "--tls-verify=false" || true; }

if [ -z "${HERMES_ENGINE_URL:-}" ]; then
  HERMES_ENGINE_URL="$(git -C "$HERE" remote get-url origin | sed -E 's#^git@github\.com:#https://github.com/#')"
fi

registry() {
  if ! "$ENGINE" exec "$NODE" grep -q 'config_path = "/etc/containerd/certs.d"' /etc/containerd/config.toml; then
    echo "o cluster '$CLUSTER_NAME' foi criado antes do kind.yaml ligar o /etc/containerd/certs.d:"
    echo "recrie com ./down.sh e ./up.sh (o banco.sh precisa disso para o registry local)"
    exit 1
  fi
  if ! "$ENGINE" container inspect "$REGISTRY_NAME" >/dev/null 2>&1; then
    log "subindo o registry local ($REGISTRY -> $REGISTRY_NAME:5000 na rede kind)"
    "$ENGINE" run -d --restart=always --name "$REGISTRY_NAME" --network kind \
      -p "127.0.0.1:5001:5000" "$REGISTRY_IMAGE" >/dev/null
  fi
  # containerd do nó: "localhost:5001" é o contêiner do registry, por http.
  "$ENGINE" exec "$NODE" mkdir -p "/etc/containerd/certs.d/$REGISTRY"
  printf '[host."http://%s:5000"]\n' "$REGISTRY_NAME" |
    "$ENGINE" exec -i "$NODE" tee "/etc/containerd/certs.d/$REGISTRY/hosts.toml" >/dev/null
}

# Constrói e empurra; imprime o digest. $1 = imagem:tag, $2 = contexto, demais = args do build.
build_push() {
  local ref="$1" ctx="$2" digest_file
  shift 2
  digest_file="$(mktemp)"
  # shellcheck disable=SC2046
  "$ENGINE" build -q $(push_flags) -t "$ref" "$@" "$ctx" >/dev/null
  # shellcheck disable=SC2046
  "$ENGINE" push -q $(push_flags) --digestfile "$digest_file" "$ref" >/dev/null
  cat "$digest_file"
  rm -f "$digest_file"
}

# Imagem de migração da versão $1; com $2=quebrado, leva um changeSet que falha.
migracao() {
  local versao="$1" ctx base_digest
  base_digest="$(build_push "$REGISTRY/hermes-liquibase:dev" "$ROOT/images/hermes-liquibase")"
  ctx="$(mktemp -d)"
  cp -r "$HERE/banco/infra" "$HERE/banco/Dockerfile" "$ctx/"
  if [ "${2:-}" = quebrado ]; then
    cat >"$ctx/infra/database/liquibase/exemplo-api/changes/003-quebrado.sql" <<'EOF'
--liquibase formatted sql

--changeset exemplo-api:4
ALTER TABLE tabela_que_nao_existe ADD COLUMN x INT;
--rollback SELECT 1;
EOF
  fi
  # --no-cache: o cache do buildah reaproveita o "ENV HERMES_VERSAO=${VERSAO}" de outra versão.
  build_push "$REGISTRY/exemplo-api-banco:$versao" "$ctx" --no-cache \
    --build-arg "BASE=$REGISTRY/hermes-liquibase@$base_digest" --build-arg "VERSAO=$versao"
  rm -rf "$ctx"
}

# O que um PR de promoção faria: troca os dois digests do overlay (aqui, pela Application).
promover() {
  local app_digest="$1" banco_digest="$2"
  k -n argocd patch application "$APP" --type merge -p "{\"spec\":{\"source\":{\"kustomize\":{\"images\":[
    \"$APP_IMAGE@$app_digest\", \"$REGISTRY/exemplo-api-banco@$banco_digest\"]}}}}" >/dev/null
}

inicio_operacao() {
  k -n argocd get application "$APP" -o jsonpath='{.status.operationState.startedAt}' 2>/dev/null || true
}

# Espera uma sincronização nova (iniciada depois de $1) terminar. Até 6 min.
esperar() {
  local antes="$1" fase=""
  for _ in $(seq 1 90); do
    if [ "$(inicio_operacao)" != "$antes" ]; then
      fase="$(k -n argocd get application "$APP" -o jsonpath='{.status.operationState.phase}' 2>/dev/null || true)"
      case "$fase" in Succeeded | Failed | Error) break ;; esac
    fi
    sleep 4
  done
  echo "sincronização: ${fase:-sem resultado}"
}

estado() {
  log "Application"
  k -n argocd get application "$APP" \
    -o custom-columns='NOME:.metadata.name,SYNC:.status.sync.status,HEALTH:.status.health.status,OPERACAO:.status.operationState.phase'
  k -n argocd get application "$APP" -o jsonpath='{.status.operationState.message}{"\n"}'
  log "Jobs e pods em $NS"
  k -n "$NS" get jobs,pods -o wide 2>/dev/null || true
  log "imagem do app no ar"
  k -n "$NS" get deploy exemplo-api -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}' 2>/dev/null || true
  log "resumo do último Job PreSync"
  k -n "$NS" logs job/exemplo-api-banco 2>/dev/null | grep '^hermes-banco:' || true
  log "DATABASECHANGELOG"
  k -n "$NS" exec deploy/postgres -- psql -U postgres -d app -c \
    'SELECT id, filename, tag, labels, dateexecuted FROM databasechangelog ORDER BY orderexecuted' 2>/dev/null || true
}

subir() {
  k get nodes >/dev/null || { echo "cluster '$CLUSTER_NAME' fora do ar: rode ./up.sh antes"; exit 1; }
  registry

  log "Postgres no namespace $NS (no lugar do banco de verdade: fica fora da Application)"
  k create namespace "$NS" --dry-run=client -o yaml | k apply -f - >/dev/null
  if ! k -n "$NS" get secret postgres >/dev/null 2>&1; then
    # Senha aleatória, só no cluster; o Secret <target>-banco é o que o Job lê.
    senha="$(head -c 18 /dev/urandom | base64 | tr -d '/+=')"
    k -n "$NS" create secret generic postgres --from-literal=senha="$senha" >/dev/null
    k -n "$NS" create secret generic exemplo-api-banco \
      --from-literal=url="jdbc:postgresql://postgres:5432/app" \
      --from-literal=usuario=postgres --from-literal=senha="$senha" >/dev/null
    unset senha
  fi
  sed "s#POSTGRES_IMAGE#$POSTGRES_IMAGE#" "$HERE/banco/postgres.yaml" | k -n "$NS" apply -f - >/dev/null
  k -n "$NS" rollout status deploy/postgres --timeout=180s

  log "construindo hermes-liquibase e a imagem de migração 0.1.0"
  banco_digest="$(migracao 0.1.0)"
  echo "exemplo-api-banco:0.1.0 @ $banco_digest"

  log "Application $APP ($HERMES_ENGINE_URL @ $HERMES_REVISION)"
  antes="$(inicio_operacao)"
  k apply -f - >/dev/null <<EOF
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: $APP
  namespace: argocd
  labels: {hermes/repo: exemplo-banco, hermes/target: exemplo-api, hermes/env: dev}
spec:
  project: default
  source:
    repoURL: $HERMES_ENGINE_URL
    targetRevision: $HERMES_REVISION
    path: $OVERLAY
    kustomize:   # já com os digests: a primeira sincronização usa a imagem construída
      images: ["$APP_IMAGE@$APP_V1", "$REGISTRY/exemplo-api-banco@$banco_digest"]
  destination:
    server: https://kubernetes.default.svc
    namespace: $NS
  syncPolicy:
    automated: {prune: true, selfHeal: true}
    # Sem isto, o Argo CD 3 tenta a sincronização falha mais 5 vezes, e o Job do banco roda de
    # novo em cada uma. Migração que falhou espera um PR, não uma nova tentativa (ADR 0037).
    retry: {limit: 0}
EOF
  esperar "$antes"
  estado
}

quebrar() {
  local versao="${1:-0.2.0}" digest antes
  log "promovendo a $versao: app novo + changeSet quebrado"
  digest="$(migracao "$versao" quebrado)"
  antes="$(inicio_operacao)"
  promover "$APP_V2" "$digest"
  esperar "$antes"
  estado
}

consertar() {
  local versao="${1:-0.3.0}" digest antes
  log "promovendo a $versao: app novo, sem o changeSet quebrado"
  digest="$(migracao "$versao")"
  antes="$(inicio_operacao)"
  promover "$APP_V2" "$digest"
  esperar "$antes"
  estado
}

apagar() {
  k -n argocd delete application "$APP" --ignore-not-found
  k delete namespace "$NS" --ignore-not-found
  "$ENGINE" rm -f "$REGISTRY_NAME" >/dev/null 2>&1 || true
}

case "${1:-subir}" in
  subir) subir ;;
  quebrar) quebrar "${2:-}" ;;
  consertar) consertar "${2:-}" ;;
  estado) estado ;;
  apagar) apagar ;;
  *) echo "uso: $0 [subir|quebrar|consertar|estado|apagar]"; exit 2 ;;
esac
