#!/usr/bin/env bash
# Mostra cada ambiente: Application, sync/health, commit do git e a imagem que está rodando.
set -euo pipefail
CTX="kind-${CLUSTER_NAME:-hermes}"
k() { kubectl --context "$CTX" "$@"; }

echo "== Applications do Argo CD"
k -n argocd get applications -l hermes/repo \
  -o custom-columns='APLICACAO:.metadata.name,NAMESPACE:.spec.destination.namespace,SYNC:.status.sync.status,HEALTH:.status.health.status,COMMIT:.status.sync.revision' |
  awk 'NR==1{print;next}{ $5=substr($5,1,7); print }' | column -t

echo
echo "== Imagem em cada ambiente (digest pedido no overlay -> digest do pod rodando)"
printf '%-45s %-20s %-8s %s\n' APLICACAO DEPLOYMENT PRONTOS "DIGEST (overlay | pod)"
for app in $(k -n argocd get applications -l hermes/repo -o jsonpath='{.items[*].metadata.name}'); do
  ns="$(k -n argocd get application "$app" -o jsonpath='{.spec.destination.namespace}')"
  deps="$(k -n argocd get application "$app" -o jsonpath='{range .status.resources[?(@.kind=="Deployment")]}{.name}{" "}{end}')"
  for d in $deps; do
    want="$(k -n "$ns" get deploy "$d" -o jsonpath='{.spec.template.spec.containers[0].image}' 2>/dev/null || true)"
    ready="$(k -n "$ns" get deploy "$d" -o jsonpath='{.status.readyReplicas}/{.spec.replicas}' 2>/dev/null || true)"
    sel="$(k -n "$ns" get deploy "$d" -o go-template='{{range $k,$v := .spec.selector.matchLabels}}{{$k}}={{$v}},{{end}}' 2>/dev/null || true)"
    running="$(k -n "$ns" get pods -l "${sel%,}" --field-selector=status.phase=Running \
      -o jsonpath='{.items[0].status.containerStatuses[0].imageID}' 2>/dev/null || true)"
    [ -n "${ready%%/*}" ] || ready="0${ready}"
    if [ -z "$running" ]; then   # nada rodando: mostra o motivo (ex.: ImagePullBackOff)
      running="($(k -n "$ns" get pods -l "${sel%,}" \
        -o jsonpath='{.items[0].status.containerStatuses[0].state.waiting.reason}' 2>/dev/null || true))"
    fi
    printf '%-45s %-20s %-8s %s | %s\n' "$app" "$d" "$ready" "${want##*@sha256:}" "${running##*@sha256:}"
  done
done | sed -E 's/([0-9a-f]{12})[0-9a-f]{52}/\1/g'
