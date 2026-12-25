#!/usr/bin/env bash
# Sestaví image, nahraje je do k3d a nasadí aplikaci. Spouštěj z kořene projektu (Git Bash / Linux / macOS):
#   ./k8s/deploy.sh                 build + deploy + port-forward na http://localhost:8080
#   ./k8s/deploy.sh --no-forward    bez port-forwardu
# Opakované spuštění po změně kódu je bezpečné: znovu sestaví image a restartuje pody.
set -euo pipefail
cd "$(dirname "$0")/.."

CLUSTER=${CLUSTER:-repairs}
NAMESPACE=tenant-repairs
PORT=${PORT:-8080}
KUBECTL=(kubectl --context "k3d-$CLUSTER")

[[ -f .env ]] || { echo "chybí .env - zkopíruj .env.example a doplň klíče" >&2; exit 1; }
# hodnota z prostředí má přednost před .env:  LLM_PROVIDER=anthropic ./k8s/deploy.sh
env_value() { if [[ -n "${!1+x}" ]]; then echo "${!1}"; else grep -E "^$1=" .env | tail -1 | cut -d= -f2- || true; fi; }

# 1. cluster
if ! k3d cluster get "$CLUSTER" >/dev/null 2>&1; then
  echo "==> vytvářím k3d cluster $CLUSTER"
  k3d cluster create --config k8s/cluster.yaml
fi
k3d cluster start "$CLUSTER" >/dev/null

# 2. image (bez registry: docker build + k3d image import)
echo "==> build"
docker build -q -f mcp_server/Dockerfile -t localhost/repairs-mcp:1.0 .
docker build -q -t localhost/repairs-app:1.0 app
echo "==> import do k3d"
k3d image import localhost/repairs-mcp:1.0 localhost/repairs-app:1.0 -c "$CLUSTER"

# 3. Secret z .env - jen klíče a heslo; soubor se nikam neukládá a do Gitu nejde
"${KUBECTL[@]}" apply -f k8s/namespace.yaml
secret_file=$(mktemp)
trap 'rm -f "$secret_file"' EXIT
grep -E '^(PGPASSWORD|OPENAI_API_KEY|ANTHROPIC_API_KEY|LITELLM_API_KEY)=.+' .env > "$secret_file" || true
grep -q '^PGPASSWORD=' "$secret_file" || echo "PGPASSWORD=repairs-$(date +%s)" >> "$secret_file"
"${KUBECTL[@]}" -n "$NAMESPACE" create secret generic repairs-secrets --from-env-file="$secret_file" \
  --dry-run=client -o yaml | "${KUBECTL[@]}" apply -f -

# 4. manifesty; seed Job je neměnný objekt - smazat a pustit znovu (je idempotentní)
"${KUBECTL[@]}" -n "$NAMESPACE" delete job seed --ignore-not-found
# volba modelu z .env se doplní do ConfigMap PŘED apply (v Gitu má výchozí hodnoty) - seed Job startuje hned
# a s výchozím nastavením by spočítal embeddingy jiným modelem, než jakým se pak hledá
"${KUBECTL[@]}" kustomize k8s/ | sed \
  -e "s|^  LLM_PROVIDER: .*|  LLM_PROVIDER: \"$(env_value LLM_PROVIDER)\"|" \
  -e "s|^  LLM_MODEL: .*|  LLM_MODEL: \"$(env_value LLM_MODEL)\"|" \
  -e "s|^  EMBEDDING_PROVIDER: .*|  EMBEDDING_PROVIDER: \"$(env_value EMBEDDING_PROVIDER)\"|" \
  | "${KUBECTL[@]}" apply -f -

# 5. počkat na data a restartovat pody (tag zůstává 1.0, apply sám pod nevymění)
echo "==> seed"
"${KUBECTL[@]}" -n "$NAMESPACE" wait --for=condition=complete job/seed --timeout=600s
"${KUBECTL[@]}" -n "$NAMESPACE" logs job/seed | tail -3
"${KUBECTL[@]}" -n "$NAMESPACE" rollout restart deploy/mcp-server deploy/backend
"${KUBECTL[@]}" -n "$NAMESPACE" rollout status deploy/mcp-server --timeout=300s
"${KUBECTL[@]}" -n "$NAMESPACE" rollout status deploy/backend --timeout=300s
"${KUBECTL[@]}" -n "$NAMESPACE" get pods -o wide

[[ "${1:-}" == "--no-forward" ]] && exit 0
echo "==> http://localhost:$PORT  (chat)   http://localhost:$PORT/manager  (správce)   Ctrl-C = konec"
trap 'exit 0' INT
while true; do  # port-forward skončí, když se pod vymění - spustí se znovu
  "${KUBECTL[@]}" -n "$NAMESPACE" port-forward svc/backend "$PORT:80" || true
  sleep 1
done
