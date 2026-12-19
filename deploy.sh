#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

COMMAND="${1:-deploy}"
WORKER_COUNT="${WORKERS:-2}"
TF_DIR="$ROOT/infra/terraform"
ANSIBLE_DIR="$ROOT/infra/ansible"
DEPLOY_DIR="$ROOT/.deploy"
CLOUD_ENV_DEFAULT="$ROOT/../cloud_project/.env"

log() { printf '[deploy] %s\n' "$*"; }
die() { printf '[deploy] ERROR: %s\n' "$*" >&2; exit 1; }

load_env_file() {
  local file="$1"
  [[ -f "$file" ]] || return 0
  set -a
  # shellcheck disable=SC1090
  source "$file"
  set +a
}

resolve_credentials() {
  load_env_file "$CLOUD_ENV_DEFAULT"
  load_env_file "${CLOUD_PROJECT_ENV:-}"
  load_env_file "$ROOT/.env"

  export OS_AUTH_URL="${OS_AUTH_URL:-}"
  export OS_USERNAME="${OS_USERNAME:-}"
  export OS_PASSWORD="${OS_PASSWORD:-}"
  export OS_PROJECT_NAME="${OS_PROJECT_NAME:-student}"
  export OS_USER_DOMAIN_NAME="${OS_USER_DOMAIN_NAME:-Default}"
  export OS_INTERFACE="${OS_INTERFACE:-public}"
  export OS_IDENTITY_API_VERSION=3

  if [[ -z "${OVPN_FILE:-}" ]]; then
    if [[ -f "$ROOT/../cloud_project/student (2).ovpn" ]]; then
      OVPN_FILE="$ROOT/../cloud_project/student (2).ovpn"
    elif [[ -f "$ROOT/../cloud_project/student.ovpn" ]]; then
      OVPN_FILE="$ROOT/../cloud_project/student.ovpn"
    fi
  fi

  if [[ -z "${SSH_KEY_PATH:-}" ]]; then
    if [[ -n "${TRAIN_SSH_KEY_PATH:-}" && -f "${TRAIN_SSH_KEY_PATH}" ]]; then
      SSH_KEY_PATH="$TRAIN_SSH_KEY_PATH"
    elif [[ -f "$HOME/.ssh/id_ed25519" ]]; then
      SSH_KEY_PATH="$HOME/.ssh/id_ed25519"
    elif [[ -f "$HOME/.ssh/id_rsa" ]]; then
      SSH_KEY_PATH="$HOME/.ssh/id_rsa"
    fi
  fi
  if [[ -z "${SSH_JUMP_HOST:-}" && -n "${TRAIN_SSH_HOST:-}" ]]; then
    SSH_JUMP_HOST="$TRAIN_SSH_HOST"
  fi
  if [[ -z "${SSH_JUMP_USER:-}" && -n "${TRAIN_SSH_USER:-}" ]]; then
    SSH_JUMP_USER="$TRAIN_SSH_USER"
  fi
}

need_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "Required tool is missing: $1"
}

check_vpn_and_keystone() {
  log "Checking OpenStack Keystone reachability"
  if ! curl -fsS -m 15 "${OS_AUTH_URL%/}" >/dev/null; then
    die "Keystone is unreachable. Connect OpenVPN first (Windows client is more reliable than WSL)."
  fi
}

print_quota_summary() {
  log "Checking OpenStack quotas without printing secrets"
  python3 - <<'PY'
import json, os, urllib.request
auth_url = os.environ["OS_AUTH_URL"].rstrip("/")
token_url = auth_url + ("/auth/tokens" if auth_url.endswith("/v3") else "/v3/auth/tokens")
body = {
  "auth": {
    "identity": {"methods": ["password"], "password": {"user": {
      "name": os.environ["OS_USERNAME"],
      "domain": {"name": os.environ.get("OS_USER_DOMAIN_NAME", "Default")},
      "password": os.environ["OS_PASSWORD"],
    }}},
    "scope": {"project": {"name": os.environ.get("OS_PROJECT_NAME", "student"),
                          "domain": {"name": os.environ.get("OS_USER_DOMAIN_NAME", "Default")}}},
  }
}
req = urllib.request.Request(token_url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=20) as resp:
    token = resp.headers.get("X-Subject-Token")
    catalog = json.loads(resp.read().decode())
compute = None
network = None
for svc in catalog["token"]["catalog"]:
    for ep in svc.get("endpoints", []):
        if ep.get("interface") != "public":
            continue
        if svc.get("type") == "compute":
            compute = ep["url"].rstrip("/")
        if svc.get("type") == "network":
            network = ep["url"].rstrip("/")
headers = {"X-Auth-Token": token}
def get(url):
    r = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(r, timeout=20) as resp:
        return json.loads(resp.read().decode())
limits = get(compute + "/limits")["limits"]["absolute"]
print(f"[deploy] instances {limits.get('totalInstancesUsed')}/{limits.get('maxTotalInstances')}")
print(f"[deploy] cores {limits.get('totalCoresUsed')}/{limits.get('maxTotalCores')}")
print(f"[deploy] ram_mb {limits.get('totalRAMUsed')}/{limits.get('maxTotalRAMSize')}")
fips = get(network + "/v2.0/floatingips").get("floatingips", [])
free = [f for f in fips if not f.get("port_id")]
print(f"[deploy] floating_ips total={len(fips)} free={len(free)}")
PY
}

ensure_k0s_binary() {
  mkdir -p "$DEPLOY_DIR"
  local dest="$DEPLOY_DIR/k0s"
  if [[ ! -x "$dest" ]]; then
    log "Downloading k0s binary for offline install"
    curl -fsSL -o "$dest" "https://github.com/k0sproject/k0s/releases/download/v1.37.4+k0s.0/k0s-v1.37.4+k0s.0-amd64"
    chmod +x "$dest"
  fi
  export K0S_LOCAL_BINARY="$dest"
}

check_tools() {
  need_cmd terraform
  need_cmd ansible-playbook
  need_cmd ssh
  need_cmd curl
  need_cmd python3
}

ensure_ssh_pubkey() {
  [[ -n "${SSH_KEY_PATH:-}" && -f "$SSH_KEY_PATH" ]] || die "SSH private key not found. Set SSH_KEY_PATH."
  if [[ ! -f "${SSH_KEY_PATH}.pub" ]]; then
    ssh-keygen -y -f "$SSH_KEY_PATH" > "${SSH_KEY_PATH}.pub"
  fi
}

terraform_apply() {
  mkdir -p "$DEPLOY_DIR"
  ensure_ssh_pubkey
  terraform -chdir="$TF_DIR" init -input=false
  local extra=()
  extra+=(-var "worker_count=${WORKER_COUNT}")
  extra+=(-var "ssh_public_key_path=${SSH_KEY_PATH}.pub")
  if [[ -n "${OS_KEYPAIR_NAME:-}" ]]; then
    extra+=(-var "keypair_name=${OS_KEYPAIR_NAME}")
  fi
  if [[ -n "${EXTERNAL_NETWORK_NAME:-}" ]]; then
    extra+=(-var "external_network_name=${EXTERNAL_NETWORK_NAME}")
  fi
  if [[ -n "${REUSE_FLOATING_IP:-}" ]]; then
    extra+=(-var "reuse_floating_ip=${REUSE_FLOATING_IP}")
  fi
  extra+=(-var "assign_floating_ip=${ASSIGN_FLOATING_IP:-false}")
  extra+=(-var "image_name=${OS_IMAGE_NAME:-ubuntu-24.04}")
  terraform -chdir="$TF_DIR" apply -input=false -auto-approve "${extra[@]}"
  python3 "$ROOT/infra/openstack_allow_pod_cidrs.py"
  terraform -chdir="$TF_DIR" output -raw ansible_inventory > "$ANSIBLE_DIR/inventory.ini"
  {
    echo
    echo "[all:vars]"
    echo "ansible_ssh_private_key_file=${SSH_KEY_PATH}"
    if [[ -n "${SSH_JUMP_HOST:-}" ]]; then
      echo "ansible_ssh_common_args=-o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o ProxyCommand=\"ssh -i ${SSH_KEY_PATH} -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -W %h:%p ${SSH_JUMP_USER:-ubuntu}@${SSH_JUMP_HOST}\""
    fi
  } >> "$ANSIBLE_DIR/inventory.ini"
}

build_and_save_images() {
  mkdir -p "$DEPLOY_DIR/images"
  if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    log "Building container images"
    docker build -t weather-forecast-api:local "$ROOT"
    docker build -t weather-forecast-frontend:local "$ROOT/app/frontend-app"
    docker pull postgres:15
    if ! docker pull minio/minio:latest; then
      docker pull bitnamilegacy/minio:latest
      docker tag bitnamilegacy/minio:latest minio/minio:latest
    fi
    docker pull rancher/local-path-provisioner:v0.0.30
    docker pull busybox:latest
    docker pull registry.k8s.io/metrics-server/metrics-server:v0.9.2 || true
    docker save weather-forecast-api:local -o "$DEPLOY_DIR/images/weather-forecast-api.tar"
    docker save weather-forecast-frontend:local -o "$DEPLOY_DIR/images/weather-forecast-frontend.tar"
    docker save postgres:15 -o "$DEPLOY_DIR/images/postgres-15.tar"
    docker save minio/minio:latest -o "$DEPLOY_DIR/images/minio.tar"
    docker save rancher/local-path-provisioner:v0.0.30 -o "$DEPLOY_DIR/images/local-path-provisioner.tar"
    docker save busybox:latest -o "$DEPLOY_DIR/images/busybox.tar"
    docker image inspect registry.k8s.io/metrics-server/metrics-server:v0.9.2 >/dev/null 2>&1 && \
      docker save registry.k8s.io/metrics-server/metrics-server:v0.9.2 -o "$DEPLOY_DIR/images/metrics-server.tar" || true
  else
    log "Docker is unavailable; expecting prebuilt archives in .deploy/images"
    [[ -f "$DEPLOY_DIR/images/weather-forecast-api.tar" ]] || die "No Docker and no image archives"
  fi
}

run_ansible() {
  export ANSIBLE_PRIVATE_KEY_FILE="$SSH_KEY_PATH"
  ansible-playbook -i "$ANSIBLE_DIR/inventory.ini" "$ANSIBLE_DIR/site.yml" \
    --private-key "$SSH_KEY_PATH" \
    -e "k0s_local_binary=${K0S_LOCAL_BINARY:-}"
}

print_endpoints() {
  local host
  host="$(terraform -chdir="$TF_DIR" output -raw control_floating_ip || true)"
  if [[ -z "$host" ]]; then
    host="$(terraform -chdir="$TF_DIR" output -raw control_internal_ip)"
    log "No floating IP assigned; use the VPN route to the control plane internal address"
  fi
  log "Frontend: http://${host}:30080/weather-forecast/"
  log "API:      http://${host}:30080/forecast"
  log "Health:   http://${host}:30080/health"
}

cmd_deploy() {
  resolve_credentials
  check_tools
  check_vpn_and_keystone
  print_quota_summary
  ensure_k0s_binary
  terraform_apply
  build_and_save_images
  run_ansible
  print_endpoints
}

cmd_status() {
  resolve_credentials
  terraform -chdir="$TF_DIR" output || true
  if [[ -f "$ANSIBLE_DIR/inventory.ini" ]]; then
    ansible -i "$ANSIBLE_DIR/inventory.ini" control -m shell -a "k0s kubectl -n weather-forecast get nodes,pods,svc,jobs,cronjobs" --private-key "$SSH_KEY_PATH" || true
  fi
}

cmd_update() {
  resolve_credentials
  check_tools
  ensure_k0s_binary
  build_and_save_images
  run_ansible
  print_endpoints
}

cmd_scale() {
  resolve_credentials
  check_tools
  check_vpn_and_keystone
  print_quota_summary
  ensure_k0s_binary
  terraform_apply
  run_ansible
  print_endpoints
}

cmd_destroy() {
  resolve_credentials
  check_tools
  terraform -chdir="$TF_DIR" destroy -input=false -auto-approve \
    -var "worker_count=${WORKER_COUNT}" \
    -var "ssh_public_key_path=${SSH_KEY_PATH}.pub"
}

case "$COMMAND" in
  deploy) cmd_deploy ;;
  status) cmd_status ;;
  update) cmd_update ;;
  scale) cmd_scale ;;
  destroy) cmd_destroy ;;
  *) die "Unknown command: $COMMAND (deploy|status|update|scale|destroy)" ;;
esac
