#!/usr/bin/env bash
# Sobe (ou atualiza) o cluster local do Hermes: kind + Argo CD + ApplicationSet.
# Idempotente: rodar de novo só ajusta o que faltar.
#
# Uso:
#   GHCR_TOKEN=$(gh auth token) ./up.sh                 # repos de repos.txt
#   GHCR_TOKEN=... ./up.sh <repo> https://github.com/<org>/<outro-repo> ...
#
# Variáveis (todas opcionais):
#   HERMES_REPOS      repos separados por espaço: nome ou URL git (padrão: repos.txt ao lado)
#   HERMES_ORG        org do GitHub para os nomes sem URL (padrão: a org do remote origin
#                     deste checkout do hermes-engine)
#   HERMES_REVISION   branch que o Argo CD acompanha (padrão: main)
#   CLUSTER_NAME      nome do cluster kind (padrão: hermes)
#   GHCR_TOKEN        token com leitura de pacotes; se vazio, não cria imagePullSecret
#   GHCR_USER         usuário do registry (padrão: hermes; com token clássico qualquer nome serve)
#   REGISTRY          registry das imagens (padrão: ghcr.io)
#   CD_APP_ID, CD_APP_INSTALLATION_ID, CD_APP_KEY_FILE
#                     GitHub App do CD (Deployments: write) para o Argo CD Notifications postar o
#                     GitHub Deployment que o Hermes espera (ADR 0031). Preferida.
#   CD_GITHUB_TOKEN   sem App: token com Deployments (escrita) nos repos. Sobe o relay local
#                     (relay/relay.py), que recebe o webhook do Notifications e posta o
#                     Deployment. O token só vai, por pipe, para um Secret no cluster.
#                     Sem App e sem token: sem notificação.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLUSTER_NAME="${CLUSTER_NAME:-hermes}"
HERMES_REVISION="${HERMES_REVISION:-main}"
REGISTRY="${REGISTRY:-ghcr.io}"
GHCR_USER="${GHCR_USER:-hermes}"
PULL_SECRET="registry-pull"

# Versões fixas (troque aqui, num lugar só).
ARGOCD_VERSION="v3.6.3"
KIND_NODE_IMAGE="kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5"

export KIND_EXPERIMENTAL_PROVIDER="${KIND_EXPERIMENTAL_PROVIDER:-podman}"
CTX="kind-${CLUSTER_NAME}"
k() { kubectl --context "$CTX" "$@"; }
log() { printf '\n==> %s\n' "$*"; }

for bin in kind kubectl; do
  command -v "$bin" >/dev/null || { echo "falta '$bin' no PATH (veja o README)"; exit 1; }
done

# --- lista de repositórios -------------------------------------------------------------
if [ "$#" -gt 0 ]; then
  REPOS="$*"
elif [ -n "${HERMES_REPOS:-}" ]; then
  REPOS="$HERMES_REPOS"
else
  REPOS="$(grep -vE '^\s*(#|$)' "$HERE/repos.txt" | tr '\n' ' ')"
fi
[ -n "${REPOS// /}" ] || { echo "nenhum repositório informado"; exit 1; }

# Nomes sem URL viram https://github.com/<org>/<nome>; a org padrão é a do origin deste checkout.
if [ -z "${HERMES_ORG:-}" ]; then
  origin="$(git -C "$HERE" remote get-url origin 2>/dev/null || true)"
  HERMES_ORG="$(printf '%s' "$origin" | sed -nE 's#^.*github\.com[:/]([^/]+)/.*$#\1#p')"
fi
urls=""
for r in $REPOS; do
  case "$r" in
    http*://*) urls+="$r " ;;
    *) [ -n "$HERMES_ORG" ] || { echo "defina HERMES_ORG (org do GitHub dos repos)"; exit 1; }
       urls+="https://github.com/${HERMES_ORG}/${r} " ;;
  esac
done
REPOS="$urls"

# Cada pod (e o próprio kind) gasta instâncias inotify do SEU usuário; 128 (padrão comum) não basta.
inotify="$(cat /proc/sys/fs/inotify/max_user_instances 2>/dev/null || echo 0)"
if [ "$inotify" -lt 512 ]; then
  cat <<EOF
AVISO: fs.inotify.max_user_instances=$inotify. Com menos de 512, pods caem com
"too many open files" / "inotify instances has been reached". Para corrigir (precisa de root):
  sudo sysctl -w fs.inotify.max_user_instances=512
  echo fs.inotify.max_user_instances=512 | sudo tee /etc/sysctl.d/99-kind.conf
EOF
fi

# --- 1. cluster kind ------------------------------------------------------------------
if kind get clusters 2>/dev/null | grep -qx "$CLUSTER_NAME"; then
  log "cluster kind '$CLUSTER_NAME' já existe"
else
  log "criando cluster kind '$CLUSTER_NAME' (provider: $KIND_EXPERIMENTAL_PROVIDER)"
  kind create cluster --name "$CLUSTER_NAME" --image "$KIND_NODE_IMAGE" \
    --config "$HERE/kind.yaml" --wait 120s
fi

# --- 2. Argo CD -----------------------------------------------------------------------
log "instalando Argo CD $ARGOCD_VERSION (manifest oficial)"
k create namespace argocd --dry-run=client -o yaml | k apply -f - >/dev/null
k apply -n argocd --server-side --force-conflicts \
  -f "https://raw.githubusercontent.com/argoproj/argo-cd/${ARGOCD_VERSION}/manifests/install.yaml" >/dev/null

# Polling curto: o Argo CD olha o git a cada 60s (o padrão é 180s).
current="$(k -n argocd get cm argocd-cm -o jsonpath='{.data.timeout\.reconciliation}' 2>/dev/null || true)"
if [ "$current" != "60s" ]; then
  k -n argocd patch cm argocd-cm --type merge -p '{"data":{"timeout.reconciliation":"60s"}}' >/dev/null
  k -n argocd rollout restart statefulset/argocd-application-controller >/dev/null
  k -n argocd rollout restart deployment/argocd-repo-server deployment/argocd-applicationset-controller >/dev/null
fi
# Sem verificação GPG de commits (não usamos aqui): o repo-server deixa de abrir um watcher
# inotify, que derruba o pod em máquinas com fs.inotify.max_user_instances baixo.
k -n argocd set env deployment/argocd-repo-server ARGOCD_GPG_ENABLED=false >/dev/null
log "esperando o Argo CD ficar pronto"
k -n argocd rollout status statefulset/argocd-application-controller --timeout=300s
for d in argocd-server argocd-repo-server argocd-applicationset-controller argocd-redis; do
  k -n argocd rollout status "deployment/$d" --timeout=300s
done

# --- 3. Argo CD Notifications -> GitHub Deployment (opcional, ADR 0031) -----------------
# Cada Application avisa o repositório quando aplicou um commit: environment "<env>/<target>",
# ref = o commit sincronizado. "success" quando sincronizou e ficou saudável; "failure" quando a
# sincronização falhou ou a saúde degradou (CrashLoop, por exemplo). Dois caminhos, com os
# mesmos gatilhos: a App do CD (serviço "github" do Notifications) ou, sem App, um token e o
# relay local (serviço "webhook" -> relay/relay.py -> API do GitHub).
TRIGGERS="$(cat <<'EOF'
  trigger.hermes-implantado: |
    - description: sincronizou e ficou saudável
      when: app.status.operationState != nil and app.status.operationState.phase in ['Succeeded'] and app.status.health.status == 'Healthy'
      oncePer: app.status.operationState?.syncResult?.revision
      send: [hermes-implantado]
  trigger.hermes-falhou: |
    - description: a sincronização falhou
      when: app.status.operationState != nil and app.status.operationState.phase in ['Error', 'Failed']
      oncePer: app.status.operationState?.syncResult?.revision
      send: [hermes-falhou]
    - description: sincronizou, mas a saúde degradou (CrashLoop, imagem que não baixa)
      when: app.status.operationState != nil and app.status.operationState.phase in ['Succeeded'] and app.status.health.status == 'Degraded'
      oncePer: app.status.operationState?.syncResult?.revision
      send: [hermes-falhou]
EOF
)"
annotations=""
if [ -n "${CD_APP_ID:-}" ] && [ -n "${CD_APP_INSTALLATION_ID:-}" ] && [ -n "${CD_APP_KEY_FILE:-}" ]; then
  log "configurando o Argo CD Notifications (GitHub Deployments)"
  # A chave só passa do arquivo para o Secret (nunca para argumento ou log).
  k -n argocd create secret generic argocd-notifications-secret \
    --from-file=hermes-cd-chave="$CD_APP_KEY_FILE" --dry-run=client -o yaml | k apply -f - >/dev/null
  k apply -f - <<EOF
apiVersion: v1
kind: ConfigMap
metadata:
  name: argocd-notifications-cm
  namespace: argocd
data:
  service.github: |
    appID: ${CD_APP_ID}
    installationID: ${CD_APP_INSTALLATION_ID}
    privateKey: \$hermes-cd-chave
  template.hermes-implantado: |
    message: "{{.app.metadata.name}} sincronizado e saudável"
    github:
      repoURLPath: "{{.app.spec.source.repoURL}}"
      revisionPath: "{{.app.status.operationState.syncResult.revision}}"
      deployment:
        state: success
        environment: '{{index .app.metadata.labels "hermes/env"}}/{{index .app.metadata.labels "hermes/target"}}'
        logURL: "{{.context.argocdUrl}}/applications/argocd/{{.app.metadata.name}}?operation=true"
        requiredContexts: []
        autoMerge: false
        transientEnvironment: false
  template.hermes-falhou: |
    message: "{{.app.metadata.name}}: {{.app.status.operationState.message}}"
    github:
      repoURLPath: "{{.app.spec.source.repoURL}}"
      revisionPath: "{{.app.status.operationState.syncResult.revision}}"
      deployment:
        state: failure
        environment: '{{index .app.metadata.labels "hermes/env"}}/{{index .app.metadata.labels "hermes/target"}}'
        logURL: "{{.context.argocdUrl}}/applications/argocd/{{.app.metadata.name}}?operation=true"
        requiredContexts: []
        autoMerge: false
        transientEnvironment: false
${TRIGGERS}
EOF
  annotations="
      annotations:
        notifications.argoproj.io/subscribe.hermes-implantado.github: ''
        notifications.argoproj.io/subscribe.hermes-falhou.github: ''"
elif [ -n "${CD_GITHUB_TOKEN:-}" ]; then
  log "configurando o relay local do CD (token, sem App) e o Argo CD Notifications"
  # Só os repositórios deste cluster: dono/repo de cada URL.
  allow=""
  for url in $REPOS; do
    url="${url%.git}"
    allow+="$(printf '%s' "$url" | sed -nE 's#^.*github\.com[:/]([^/]+/[^/]+)$#\1#p') "
  done
  # O token só passa por pipe (nunca vai para argumento, arquivo ou log).
  printf '%s' "$CD_GITHUB_TOKEN" |
    k -n argocd create secret generic hermes-cd-relay --from-file=token=/dev/stdin \
      --dry-run=client -o yaml | k apply -f - >/dev/null
  k -n argocd create configmap hermes-cd-relay --from-file=relay.py="$HERE/relay/relay.py" \
    --dry-run=client -o yaml | k apply -f - >/dev/null
  k apply -f - <<EOF
apiVersion: apps/v1
kind: Deployment
metadata: {name: hermes-cd-relay, namespace: argocd, labels: {app: hermes-cd-relay}}
spec:
  replicas: 1
  selector: {matchLabels: {app: hermes-cd-relay}}
  template:
    metadata:
      labels: {app: hermes-cd-relay}
      # Muda quando o script muda: o pod recomeça com o relay novo.
      annotations: {hermes/relay-sha: "$(sha256sum "$HERE/relay/relay.py" | cut -c1-16)"}
    spec:
      securityContext: {runAsNonRoot: true, runAsUser: 65534, seccompProfile: {type: RuntimeDefault}}
      automountServiceAccountToken: false
      containers:
        - name: relay
          image: docker.io/library/python:3.13-alpine
          command: [python, -u, /app/relay.py]
          env:
            - {name: ALLOW, value: "${allow% }"}
            - {name: TOKEN_FILE, value: /segredo/token}
          ports: [{containerPort: 8080}]
          readinessProbe: {httpGet: {path: /, port: 8080}}
          resources:
            requests: {cpu: 10m, memory: 32Mi}
            limits: {memory: 64Mi}
          securityContext: {allowPrivilegeEscalation: false, readOnlyRootFilesystem: true, capabilities: {drop: [ALL]}}
          volumeMounts:
            - {name: app, mountPath: /app}
            - {name: segredo, mountPath: /segredo, readOnly: true}
      volumes:
        - {name: app, configMap: {name: hermes-cd-relay}}
        - {name: segredo, secret: {secretName: hermes-cd-relay}}
---
apiVersion: v1
kind: Service
metadata: {name: hermes-cd-relay, namespace: argocd}
spec:
  selector: {app: hermes-cd-relay}
  ports: [{port: 8080, targetPort: 8080}]
EOF
  k apply -f - <<EOF
apiVersion: v1
kind: ConfigMap
metadata:
  name: argocd-notifications-cm
  namespace: argocd
data:
  service.webhook.hermes-cd: |
    url: http://hermes-cd-relay.argocd.svc:8080
    headers:
      - name: Content-Type
        value: application/json
  template.hermes-implantado: |
    webhook:
      hermes-cd:
        method: POST
        body: |
          {"repoURL": "{{.app.spec.source.repoURL}}",
           "revision": "{{.app.status.operationState.syncResult.revision}}",
           "environment": "{{index .app.metadata.labels "hermes/env"}}/{{index .app.metadata.labels "hermes/target"}}",
           "state": "success",
           "description": "{{.app.metadata.name}} sincronizado e saudável",
           "logURL": "{{.context.argocdUrl}}/applications/argocd/{{.app.metadata.name}}?operation=true"}
  template.hermes-falhou: |
    webhook:
      hermes-cd:
        method: POST
        body: |
          {"repoURL": "{{.app.spec.source.repoURL}}",
           "revision": "{{.app.status.operationState.syncResult.revision}}",
           "environment": "{{index .app.metadata.labels "hermes/env"}}/{{index .app.metadata.labels "hermes/target"}}",
           "state": "failure",
           "description": {{ printf "%s: sync %s, saúde %s" .app.metadata.name .app.status.operationState.phase .app.status.health.status | toJson }},
           "logURL": "{{.context.argocdUrl}}/applications/argocd/{{.app.metadata.name}}?operation=true"}
${TRIGGERS}
EOF
  k -n argocd rollout status deployment/hermes-cd-relay --timeout=180s
  annotations="
      annotations:
        notifications.argoproj.io/subscribe.hermes-implantado.hermes-cd: ''
        notifications.argoproj.io/subscribe.hermes-falhou.hermes-cd: ''"
else
  log "sem App do CD (CD_APP_*) nem CD_GITHUB_TOKEN: o Argo CD não posta GitHub Deployments"
fi

# --- 4. ApplicationSet -----------------------------------------------------------------
# Um gerador git (diretórios) por repositório; cada overlay vira uma Application.
generators=""
for url in $REPOS; do
  url="${url%.git}"
  name="${url##*/}"
  generators+="
    - git:
        repoURL: ${url}.git
        revision: ${HERMES_REVISION}
        directories:
          - path: infra/kubernetes/kustomize/*/overlays/*
        values:
          repo: ${name}
          url: ${url}.git
          revision: ${HERMES_REVISION}"
done

log "aplicando ApplicationSet para: $REPOS"
k apply -f - <<EOF
apiVersion: argoproj.io/v1alpha1
kind: ApplicationSet
metadata:
  name: hermes-ambientes
  namespace: argocd
spec:
  goTemplate: true
  goTemplateOptions: ["missingkey=error"]
  generators:${generators}
  template:
    metadata:
      # caminho: infra/kubernetes/kustomize/<target>/overlays/<env>
      name: '{{ .values.repo }}-{{ index .path.segments 3 }}-{{ .path.basename }}'
      labels:
        hermes/repo: '{{ .values.repo }}'
        hermes/target: '{{ index .path.segments 3 }}'
        hermes/env: '{{ .path.basename }}'${annotations}
    spec:
      project: default
      source:
        repoURL: '{{ .values.url }}'
        targetRevision: '{{ .values.revision }}'
        path: '{{ .path.path }}'
      destination:
        server: https://kubernetes.default.svc
        namespace: '{{ .values.repo }}-{{ .path.basename }}'
      syncPolicy:
        automated:
          prune: true
          selfHeal: true
        # Sem nova tentativa automática: o Argo CD 3 tenta de novo uma sincronização falha
        # (5 vezes, por padrão) e o Job PreSync do banco rodaria de novo em cada uma. Migração
        # que falhou espera um PR, não outra tentativa (ADR 0037, docs/referencia/banco.md).
        retry:
          limit: 0
        syncOptions:
          - CreateNamespace=true
EOF

# --- 5. imagePullSecret (só se houver token) ----------------------------------------
log "esperando as Applications aparecerem"
for _ in $(seq 1 60); do
  n="$(k -n argocd get applications -o name 2>/dev/null | wc -l)"
  [ "$n" -gt 0 ] && break
  sleep 2
done
sleep 5   # dá tempo do gerador terminar a lista
namespaces="$(k -n argocd get applications -o jsonpath='{range .items[*]}{.spec.destination.namespace}{"\n"}{end}' | sort -u)"

if [ -n "${GHCR_TOKEN:-}" ]; then
  log "criando o imagePullSecret '$PULL_SECRET' para $REGISTRY nos namespaces dos ambientes"
  # O token só passa por pipe (nunca vai para argumento, arquivo ou log).
  auth="$(printf '%s:%s' "$GHCR_USER" "$GHCR_TOKEN" | base64 -w0)"
  for ns in $namespaces; do
    k create namespace "$ns" --dry-run=client -o yaml | k apply -f - >/dev/null
    printf '{"auths":{"%s":{"auth":"%s"}}}' "$REGISTRY" "$auth" |
      k -n "$ns" create secret generic "$PULL_SECRET" --type=kubernetes.io/dockerconfigjson \
        --from-file=.dockerconfigjson=/dev/stdin --dry-run=client -o yaml | k apply -f - >/dev/null
    k -n "$ns" patch serviceaccount default --type merge \
      -p "{\"imagePullSecrets\":[{\"name\":\"$PULL_SECRET\"}]}" >/dev/null
    # Pods criados antes do secret não herdam o imagePullSecrets: recria só esses.
    for pod in $(k -n "$ns" get pods -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{.spec.imagePullSecrets[0].name}{"\n"}{end}' | awk -F'\t' '$2==""{print $1}'); do
      k -n "$ns" delete pod "$pod" --wait=false >/dev/null
    done
    echo "  $ns ok"
  done
  unset auth
else
  log "GHCR_TOKEN vazio: sem imagePullSecret (ok se as imagens forem públicas)"
fi

# --- 6. espera e mostra ----------------------------------------------------------------
log "esperando as Applications ficarem Synced/Healthy (até 5 min)"
for _ in $(seq 1 60); do
  pend="$(k -n argocd get applications -o jsonpath='{range .items[*]}{.status.sync.status}/{.status.health.status}{"\n"}{end}' | grep -cv '^Synced/Healthy$' || true)"
  [ "$pend" -eq 0 ] && break
  sleep 5
done
"$HERE/status.sh"
cat <<EOF

Pronto. UI do Argo CD:
  kubectl --context $CTX -n argocd port-forward svc/argocd-server 8080:443
  https://localhost:8080  (usuário admin; senha: veja o README)
EOF
