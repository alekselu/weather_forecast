#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
COMMAND="${1:-deploy}"
WORKER_COUNT="${WORKERS:-2}"
NAME_PREFIX="${NAME_PREFIX:-weather-forecast}"
TF_DIR="$ROOT/infra/terraform"
ANSIBLE_DIR="$ROOT/infra/ansible"
DEPLOY_DIR="$ROOT/.deploy"
TF_STATE=""
INVENTORY_FILE=""
TOOLS_HOME="${WEATHER_TOOLS_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/weather-forecast-tools}"
export PATH="$TOOLS_HOME/bin:$PATH"
CLOUD_ENV_DEFAULT="$ROOT/../cloud-project/.env"
if [[ ! -f "$CLOUD_ENV_DEFAULT" && -f "$ROOT/../cloud_project/.env" ]]; then
  CLOUD_ENV_DEFAULT="$ROOT/../cloud_project/.env"
fi

log() { printf '[deploy] %s\n' "$*"; }
die() { printf '[deploy] ERROR: %s\n' "$*" >&2; exit 1; }
need_cmd() { command -v "$1" >/dev/null 2>&1 || die "Required tool is missing: $1"; }

normalize_path() {
  local path="$1"
  if [[ "$path" =~ ^[A-Za-z]: ]] && command -v wslpath >/dev/null 2>&1; then
    wslpath -a "$path"
  else
    printf '%s\n' "$path"
  fi
}

load_env_file() {
  local file="$1"
  [[ -f "$file" ]] || return 0
  set -a
  source <(sed 's/\r$//' "$file")
  set +a
}

resolve_credentials() {
  # Read project settings to discover an explicit reference .env, then
  # reapply project settings so local values take precedence.
  load_env_file "$ROOT/.env"
  local cloud_env reference_key
  cloud_env="$(normalize_path "${CLOUD_PROJECT_ENV:-$CLOUD_ENV_DEFAULT}")"
  if [[ -n "${CLOUD_PROJECT_ENV:-}" && ! -f "$cloud_env" ]]; then
    die "CLOUD_PROJECT_ENV does not exist: $cloud_env"
  fi
  load_env_file "$cloud_env"
  load_env_file "$ROOT/.env"
  export OS_AUTH_URL="${OS_AUTH_URL:-}"
  export OS_USERNAME="${OS_USERNAME:-}"
  export OS_PASSWORD="${OS_PASSWORD:-}"
  export OS_PROJECT_NAME="${OS_PROJECT_NAME:-student}"
  export OS_USER_DOMAIN_NAME="${OS_USER_DOMAIN_NAME:-Default}"
  export OS_INTERFACE="${OS_INTERFACE:-public}"
  export OS_IDENTITY_API_VERSION=3

  if [[ -z "${SSH_KEY_PATH:-}" ]]; then
    reference_key="$(normalize_path "${TRAIN_SSH_KEY_PATH:-}")"
    if [[ -n "$reference_key" && -f "$reference_key" ]]; then
      SSH_KEY_PATH="$reference_key"
    elif [[ -f "$HOME/.ssh/id_ed25519" ]]; then
      SSH_KEY_PATH="$HOME/.ssh/id_ed25519"
    elif [[ -f "$HOME/.ssh/id_rsa" ]]; then
      SSH_KEY_PATH="$HOME/.ssh/id_rsa"
    fi
  fi
  SSH_KEY_PATH="$(normalize_path "${SSH_KEY_PATH:-}")"
  if [[ "${USE_REFERENCE_JUMP:-false}" == "true" ]]; then
    SSH_JUMP_HOST="${SSH_JUMP_HOST:-${TRAIN_SSH_HOST:-}}"
    SSH_JUMP_USER="${SSH_JUMP_USER:-${TRAIN_SSH_USER:-ubuntu}}"
  fi
}

check_vpn_and_keystone() {
  [[ -n "$OS_AUTH_URL" ]] || die "Set OS_AUTH_URL or CLOUD_PROJECT_ENV."
  need_cmd curl
  log "Checking OpenStack Keystone reachability"
  curl -fsS -m 15 "${OS_AUTH_URL%/}" >/dev/null || die "Keystone is unreachable. Connect OpenVPN first."
}

check_tools() {
  for tool in terraform ansible-playbook ssh ssh-keygen curl python3; do
    need_cmd "$tool"
  done
}

print_quota_summary() {
  log "Checking OpenStack quotas without printing secrets"
  python3 - "$NAME_PREFIX" "$TF_STATE" <<'PY'
import json, os, sys, urllib.request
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

# A missing CI state must never silently create a second copy of an existing cluster.
prefix, state_path = sys.argv[1:]
if os.environ.get("WEATHER_TF_STATE_DIR") and not os.path.isfile(state_path):
    servers = get(compute + "/servers/detail")["servers"]
    groups = get(network + "/v2.0/security-groups")["security_groups"]
    if any(s["name"] == prefix + "-cp" or s["name"].startswith(prefix + "-worker-") for s in servers) or any(
        g["name"] == prefix + "-sg" for g in groups
    ):
        sys.exit(f"[deploy] Existing OpenStack resources for {prefix} but no Terraform state at {state_path}. Restore state before deploying.")
PY
}

ensure_k0s_binary() {
  mkdir -p "$DEPLOY_DIR"
  local dest="$DEPLOY_DIR/k0s"
  if [[ ! -x "$dest" ]]; then
    log "Downloading k0s binary for offline install"
    curl -fsSL -o "$dest.tmp" "https://github.com/k0sproject/k0s/releases/download/v1.37.4+k0s.0/k0s-v1.37.4+k0s.0-amd64"
    chmod +x "$dest.tmp"
    mv "$dest.tmp" "$dest"
  fi
  export K0S_LOCAL_BINARY="$dest"
}

prepare_k0s_bundle() {
  local bundle="$DEPLOY_DIR/k0s-images.tar"
  if [[ ! -s "$bundle" ]]; then
    log "Preparing k0s system image bundle for nodes with restricted internet"
    "$K0S_LOCAL_BINARY" airgap list-images --all | "$K0S_LOCAL_BINARY" airgap bundle-artifacts -o "$bundle.tmp"
    mv "$bundle.tmp" "$bundle"
  fi
}

ensure_ssh_pubkey() {
  [[ -n "$SSH_KEY_PATH" && -f "$SSH_KEY_PATH" ]] || die "SSH private key not found. Set SSH_KEY_PATH."
  # WSL-mounted Windows files may appear world-readable to Linux OpenSSH.
  if [[ "$SSH_KEY_PATH" == /mnt/* ]]; then
    local key_dir key_id
    key_id="$(sha256sum "$SSH_KEY_PATH" | cut -d ' ' -f 1)"
    key_dir="${XDG_CACHE_HOME:-$HOME/.cache}/weather-forecast/ssh/$key_id"
    mkdir -p "$key_dir"
    chmod 700 "$key_dir"
    if [[ ! -f "$key_dir/id" ]]; then
      install -m 600 "$SSH_KEY_PATH" "$key_dir/id"
    fi
    SSH_KEY_PATH="$key_dir/id"
  fi
  if [[ ! -f "${SSH_KEY_PATH}.pub" ]]; then
    ssh-keygen -y -f "$SSH_KEY_PATH" > "${SSH_KEY_PATH}.pub"
  fi
}

resolve_cluster_paths() {
  NAME_PREFIX="${NAME_PREFIX:-weather-forecast}"
  [[ "$NAME_PREFIX" =~ ^[a-z][a-z0-9-]*$ ]] || die "Invalid NAME_PREFIX: use lowercase letters, digits and hyphens."
  if [[ "$NAME_PREFIX" == "weather-forecast" ]]; then
    TF_STATE="$TF_DIR/terraform.tfstate"
    INVENTORY_FILE="$ANSIBLE_DIR/inventory.ini"
  else
    mkdir -p "$TF_DIR/states"
    TF_STATE="$TF_DIR/states/${NAME_PREFIX}.tfstate"
    INVENTORY_FILE="$ANSIBLE_DIR/inventory.${NAME_PREFIX}.ini"
  fi
  # Jenkins keeps state outside its disposable checkout. The live weather-forecast
  # CLI state stays in the repository even if WEATHER_TF_STATE_DIR is set.
  if [[ -n "${WEATHER_TF_STATE_DIR:-}" && "$NAME_PREFIX" != "weather-forecast" ]]; then
    local state_dir
    state_dir="$(normalize_path "$WEATHER_TF_STATE_DIR")"
    [[ "$state_dir" == /* ]] || die "WEATHER_TF_STATE_DIR must be an absolute path."
    mkdir -p -m 700 "$state_dir"
    TF_STATE="$state_dir/${NAME_PREFIX}.tfstate"
  fi
}

tf() {
  local subcmd="$1"
  shift
  terraform -chdir="$TF_DIR" "$subcmd" -state="$TF_STATE" "$@"
}

terraform_arguments() {
  TF_ARGS=(-var "worker_count=$WORKER_COUNT" -var "ssh_public_key_path=${SSH_KEY_PATH}.pub" -var "name_prefix=$NAME_PREFIX")
  [[ -z "${OS_KEYPAIR_NAME:-}" ]] || TF_ARGS+=(-var "keypair_name=$OS_KEYPAIR_NAME")
  [[ -z "${EXTERNAL_NETWORK_NAME:-}" ]] || TF_ARGS+=(-var "external_network_name=$EXTERNAL_NETWORK_NAME")
  [[ -z "${REUSE_FLOATING_IP:-}" ]] || TF_ARGS+=(-var "reuse_floating_ip=$REUSE_FLOATING_IP")
  [[ -z "${ASSIGN_FLOATING_IP:-}" ]] || TF_ARGS+=(-var "assign_floating_ip=$ASSIGN_FLOATING_IP")
  [[ -z "${OS_IMAGE_NAME:-}" ]] || TF_ARGS+=(-var "image_name=$OS_IMAGE_NAME")
  [[ -z "${CONTROL_FLAVOR:-}" ]] || TF_ARGS+=(-var "control_flavor=$CONTROL_FLAVOR")
  [[ -z "${WORKER_FLAVOR:-}" ]] || TF_ARGS+=(-var "worker_flavor=$WORKER_FLAVOR")
}

write_inventory() {
  tf output -raw ansible_inventory > "$INVENTORY_FILE"
  local ssh_args="-o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"
  if [[ -n "${SSH_JUMP_HOST:-}" ]]; then
    ssh_args="$ssh_args -o ProxyCommand='ssh -i $SSH_KEY_PATH -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -W %h:%p ${SSH_JUMP_USER:-ubuntu}@$SSH_JUMP_HOST'"
  fi
  {
    echo
    echo "[all:vars]"
    printf 'ansible_ssh_private_key_file="%s"\n' "$SSH_KEY_PATH"
    printf 'ansible_ssh_common_args=%s\n' "$ssh_args"
  } >> "$INVENTORY_FILE"
  if [[ -z "${SSH_JUMP_HOST:-}" ]]; then
    local control_ip
    control_ip="$(tf output -raw control_floating_ip || true)"
    if [[ -n "$control_ip" ]]; then
      {
        echo
        echo "[workers:vars]"
        printf 'ansible_ssh_common_args=-o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o ProxyCommand=%s\n' "'ssh -i $SSH_KEY_PATH -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -W %h:%p ubuntu@$control_ip'"
      } >> "$INVENTORY_FILE"
    fi
  fi
}

terraform_apply() {
  ensure_ssh_pubkey
  terraform_arguments
  terraform -chdir="$TF_DIR" init -input=false
  tf apply -input=false -auto-approve "${TF_ARGS[@]}"
  write_inventory
}

terraform_plan() {
  ensure_ssh_pubkey
  terraform_arguments
  terraform -chdir="$TF_DIR" init -input=false
  tf plan -input=false -no-color "${TF_ARGS[@]}"
}

docker_available() {
  # Query the Engine directly; docker info also inspects client plugins and can hang.
  command -v docker >/dev/null 2>&1 && timeout 20 docker version --format '{{.Server.Version}}' >/dev/null 2>&1
}

require_image_archives() {
  for archive in weather-forecast-api.tar weather-forecast-frontend.tar postgres-15.tar minio.tar local-path-provisioner.tar busybox.tar; do
    [[ -s "$DEPLOY_DIR/images/$archive" ]] || die "Missing image archive: $archive. Start Docker or supply the complete archive set."
  done
}

link_prebuilt_cache() {
  [[ "${USE_PREBUILT_IMAGES:-false}" == true && -n "${WEATHER_PREBUILT_DIR:-}" ]] || return 0
  local cache
  cache="$(normalize_path "$WEATHER_PREBUILT_DIR")"
  [[ "$cache" == /* ]] || die "WEATHER_PREBUILT_DIR must be an absolute path."
  [[ -d "$cache" ]] || return 0
  mkdir -p "$DEPLOY_DIR/images"
  local source destination
  for source in "$cache/images/"*.tar "$cache/k0s" "$cache/k0s-images.tar"; do
    [[ -s "$source" ]] || continue
    if [[ "$source" == "$cache/images/"* ]]; then
      destination="$DEPLOY_DIR/images/${source##*/}"
    else
      destination="$DEPLOY_DIR/${source##*/}"
    fi
    [[ -e "$destination" ]] || ln -s "$source" "$destination"
  done
}

check_image_source() {
  if [[ "${USE_PREBUILT_IMAGES:-false}" == true ]]; then
    link_prebuilt_cache
    log "Using explicitly selected prebuilt image archives"
    require_image_archives
  elif docker_available; then
    log "Docker is available for building images"
  else
    log "Docker is unavailable; checking prebuilt image archives"
    require_image_archives
  fi
}

build_and_save_images() {
  mkdir -p "$DEPLOY_DIR/images"
  if [[ "${USE_PREBUILT_IMAGES:-false}" == true ]]; then
    log "Using explicitly selected prebuilt image archives"
    require_image_archives
  elif docker_available; then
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
    require_image_archives
  fi
}

run_ansible() {
  local playbook="${1:-site.yml}"
  if (( $# > 0 )); then shift; fi
  ensure_ssh_pubkey
  [[ -f "$INVENTORY_FILE" ]] || die "Ansible inventory missing."
  export ANSIBLE_CONFIG="$ANSIBLE_DIR/ansible.cfg"
  ansible-playbook -i "$INVENTORY_FILE" "$ANSIBLE_DIR/$playbook" \
    --private-key "$SSH_KEY_PATH" \
    -e "ansible_ssh_private_key_file=$SSH_KEY_PATH" \
    -e "k0s_local_binary=${K0S_LOCAL_BINARY:-}" "$@"
}

print_endpoints() {
  local host
  host="$(tf output -raw control_floating_ip || true)"
  if [[ -z "$host" ]]; then
    host="$(tf output -raw control_internal_ip)"
  fi
  log "Frontend: http://$host:30080/weather-forecast/"
  log "API:      http://$host:30080/forecast"
  log "Ready:    http://$host:30080/ready"
}

cmd_check() {
  resolve_credentials
  resolve_cluster_paths
  check_vpn_and_keystone
  if [[ -n "${WEATHER_ENDPOINT:-}" ]]; then
    curl -fsS -m 15 "${WEATHER_ENDPOINT%/}/ready"
    echo
  fi
}
deployment_preflight() {
  check_tools
  ensure_ssh_pubkey
  check_vpn_and_keystone
  print_quota_summary
}

check_ci_worker_count() {
  if [[ -n "${WEATHER_TF_STATE_DIR:-}" && -s "$TF_STATE" ]]; then
    python3 - "$TF_STATE" "$NAME_PREFIX" "$WORKER_COUNT" <<'PY'
import json, sys
from pathlib import Path

path, prefix, workers = sys.argv[1:]
state = json.loads(Path(path).read_text())
outputs = state.get("outputs", {})
control = outputs.get("control_name", {}).get("value")
if control and control != prefix + "-cp":
    sys.exit("[deploy] Terraform state belongs to another cluster.")
previous = len(outputs.get("worker_internal_ips", {}).get("value", []))
if int(workers) < previous:
    sys.exit("[deploy] Downscaling requires migrating node-local PVCs and draining nodes first.")
PY
  fi
}

deployment_artifacts() {
  link_prebuilt_cache
  ensure_k0s_binary
  prepare_k0s_bundle
  build_and_save_images
}

cmd_deploy() {
  resolve_credentials
  resolve_cluster_paths
  deployment_preflight
  deployment_artifacts
  terraform_apply
  run_ansible
  print_endpoints
}

# The same deployment operations can be executed in separate CI stages.
cmd_deploy_stage() {
  local stage="${1:-}"
  resolve_credentials
  resolve_cluster_paths
  case "$stage" in
    preflight)
      deployment_preflight
      check_image_source
      ;;
    artifacts) deployment_artifacts ;;
    plan) terraform_plan ;;
    infrastructure)
      check_ci_worker_count
      terraform_apply
      ;;
    cluster|application)
      export K0S_LOCAL_BINARY="$DEPLOY_DIR/k0s"
      [[ -x "$K0S_LOCAL_BINARY" ]] || die "Run the artifacts stage before Ansible."
      run_ansible site.yml --tags "$stage"
      ;;
    verify)
      run_ansible verify.yml
      print_endpoints
      ;;
    endpoints) print_endpoints ;;
    *) die "Unknown deployment stage: $stage" ;;
  esac
}
cmd_status() {
  resolve_credentials
  resolve_cluster_paths
  need_cmd terraform
  need_cmd ansible
  need_cmd ssh-keygen
  ensure_ssh_pubkey
  export ANSIBLE_CONFIG="$ANSIBLE_DIR/ansible.cfg"
  tf output
  [[ -f "$INVENTORY_FILE" ]] || die "Ansible inventory missing."
  ansible -i "$INVENTORY_FILE" control -b -m command -a "k0s kubectl -n weather-forecast get nodes,pods,svc,jobs,cronjobs" -e "ansible_ssh_private_key_file=$SSH_KEY_PATH"
}
cmd_update() {
  resolve_credentials
  resolve_cluster_paths
  check_tools
  ensure_ssh_pubkey
  ensure_k0s_binary
  prepare_k0s_bundle
  build_and_save_images
  run_ansible
  print_endpoints
}
cmd_scale() {
  resolve_credentials
  resolve_cluster_paths
  check_tools
  ensure_ssh_pubkey
  check_vpn_and_keystone
  print_quota_summary
  local previous
  previous="$(tf output -json worker_internal_ips | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))')"
  [[ "$WORKER_COUNT" -ge "$previous" ]] || die "Downscaling requires migrating node-local PVCs and draining nodes first."
  ensure_k0s_binary
  prepare_k0s_bundle
  build_and_save_images
  terraform_apply
  run_ansible
  print_endpoints
}
cmd_destroy() {
  resolve_credentials
  resolve_cluster_paths
  need_cmd terraform
  need_cmd ssh-keygen
  ensure_ssh_pubkey
  terraform_arguments
  tf destroy -input=false -auto-approve "${TF_ARGS[@]}"
}

case "$COMMAND" in
  setup) bash "$ROOT/scripts/setup-deploy-tools.sh" ;;
  check) cmd_check ;;
  deploy) cmd_deploy ;;
  stage) cmd_deploy_stage "${2:-}" ;;
  status) cmd_status ;;
  update) cmd_update ;;
  scale) cmd_scale ;;
  destroy) cmd_destroy ;;
  *) die "Unknown command: $COMMAND (setup|check|deploy|stage|status|update|scale|destroy)" ;;
esac
