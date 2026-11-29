#!/usr/bin/env bash
# Apaga o cluster local (tudo some: Argo CD, ambientes e secrets).
set -euo pipefail
CLUSTER_NAME="${CLUSTER_NAME:-hermes}"
export KIND_EXPERIMENTAL_PROVIDER="${KIND_EXPERIMENTAL_PROVIDER:-podman}"
if kind get clusters 2>/dev/null | grep -qx "$CLUSTER_NAME"; then
  kind delete cluster --name "$CLUSTER_NAME"
else
  echo "cluster '$CLUSTER_NAME' não existe; nada a fazer"
fi
