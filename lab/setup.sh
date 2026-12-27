#!/usr/bin/env bash
# Gets the machine ready: tools, cluster, monitoring and the first healthy version of the app.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p bin logs work

TRIVY=0.76.1
TRIVY_SHA256=c7cbe3137fb8a48a17574bede3dd6beb16742d1e9772929940fc90082c39d9c0

echo "== 1. Trivy, the security scanner. The checksum proves the file was not changed."
if [ ! -x bin/trivy ]; then
  curl -fsSL -o work/trivy.tar.gz \
    "https://github.com/aquasecurity/trivy/releases/download/v${TRIVY}/trivy_${TRIVY}_Linux-64bit.tar.gz"
  echo "${TRIVY_SHA256}  work/trivy.tar.gz" | sha256sum -c -
  tar xzf work/trivy.tar.gz -C bin trivy
  rm work/trivy.tar.gz
fi
echo "== 2. Trivy's list of known flaws. Downloaded once, so every scan uses the same list."
bin/trivy image --download-db-only --quiet

echo "== 3. The Kubernetes cluster"
kind create cluster --config "${CLUSTER_CONFIG:-lab/cluster.yaml}" --wait 120s
KUBECTL="kubectl --context kind-msrcd-lab"

explain() {   # if a later step fails, show what the cluster says about it
  $KUBECTL describe nodes | sed -n '/^Conditions/,$p' || true
  $KUBECTL get pods -A -o wide || true
  $KUBECTL get events -A --sort-by=.lastTimestamp | tail -40 || true
  $KUBECTL -n monitoring logs deployment/prometheus --tail=30 || true
}
trap explain ERR

echo "== 4. Prometheus, which records CPU and memory use"
$KUBECTL apply -f lab/monitoring.yaml
$KUBECTL -n monitoring rollout status deployment/prometheus --timeout=300s

echo "== 5. The first healthy version of the app"
docker build --provenance=false -q -t localhost/imaging-app:good --build-arg APP_VERSION=good app
kind load docker-image localhost/imaging-app:good --name msrcd-lab
helm upgrade --install imaging chart -n imaging --create-namespace \
  --kube-context kind-msrcd-lab --wait --timeout 5m

echo "== 6. Write down every version used"
{
  echo "trivy ${TRIVY}"
  bin/trivy version --format json | python3 -c 'import json,sys; print("trivy-db", json.load(sys.stdin)["VulnerabilityDB"]["UpdatedAt"])'
  kind version
  helm version --short
  docker version --format 'docker {{.Server.Version}}'
  $KUBECTL version -o json | python3 -c 'import json,sys; print("kubernetes", json.load(sys.stdin)["serverVersion"]["gitVersion"])'
  sed '/^#/d' app/requirements.txt
  grep -h -oE '[a-z/]+:[v0-9][^ ]*@sha256:[0-9a-f]+' app/Dockerfile lab/*.yaml
} | tee logs/versions.txt
