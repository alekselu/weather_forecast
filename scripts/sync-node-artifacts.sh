#!/usr/bin/env bash
# Copy k0s binary, airgap bundle and application image archives to cluster nodes.
# Direct SSH is the default because internal IPs are reachable with VPN.
# Usage:
#   bash scripts/sync-node-artifacts.sh
#   USE_JUMP=1 bash scripts/sync-node-artifacts.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

SSH_KEY_PATH="${SSH_KEY_PATH:-/home/eager_beaver/universcity/cloud_project/secrets/anemia-k8s}"
SSH_USER="${SSH_USER:-ubuntu}"
CONTROL_IP="${CONTROL_IP:-192.168.24.34}"
WORKER_IPS="${WORKER_IPS:-192.168.24.64}"
SSH_JUMP_HOST="${SSH_JUMP_HOST:-185.216.204.167}"
USE_JUMP="${USE_JUMP:-0}"
RETRIES="${RETRIES:-5}"
LOG_FILE="${LOG_FILE:-$ROOT/.deploy/sync-node-artifacts.log}"

mkdir -p "$ROOT/.deploy"
touch "$LOG_FILE"

log() {
  local line
  line="[$(date '+%Y-%m-%d %H:%M:%S')] $*"
  printf '%s\n' "$line" | tee -a "$LOG_FILE"
}

die() {
  log "ERROR: $*"
  exit 1
}

need_file() {
  [[ -f "$1" ]] || die "Missing file: $1"
}

ssh_opts=(
  -i "$SSH_KEY_PATH"
  -o IdentitiesOnly=yes
  -o StrictHostKeyChecking=accept-new
  -o ConnectTimeout=20
  -o ServerAliveInterval=15
  -o ServerAliveCountMax=8
  -o ControlPath=none
)

if [[ "$USE_JUMP" == "1" ]]; then
  ssh_opts+=(-o "ProxyCommand=ssh -i $SSH_KEY_PATH -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20 -o ControlPath=none -W %h:%p $SSH_USER@$SSH_JUMP_HOST")
fi

RSYNC_SSH="ssh ${ssh_opts[*]}"

remote() {
  local ip="$1"
  shift
  ssh "${ssh_opts[@]}" "$SSH_USER@$ip" "$@"
}

remote_size() {
  local ip="$1"
  local path="$2"
  remote "$ip" "stat -c %s '$path' 2>/dev/null || echo 0"
}

retry() {
  local attempt=1
  local max="$RETRIES"
  until "$@"; do
    if (( attempt >= max )); then
      return 1
    fi
    log "Retry $attempt/$max failed: $*"
    attempt=$((attempt + 1))
    sleep $((attempt * 5))
  done
}

sync_file() {
  local src="$1"
  local ip="$2"
  local dest="$3"
  local expected
  expected="$(stat -c %s "$src")"
  log "rsync $(basename "$src") -> $ip:$dest ($expected bytes)"
  retry rsync -avP --partial --inplace -e "$RSYNC_SSH" "$src" "$SSH_USER@$ip:$dest"
  local actual
  actual="$(remote_size "$ip" "$dest")"
  [[ "$actual" == "$expected" ]] || die "$ip:$dest size $actual != $expected"
}

install_airgap() {
  local ip="$1"
  local expected actual
  expected="$(stat -c %s "$ROOT/.deploy/k0s-images.tar")"
  actual="$(remote_size "$ip" /var/lib/k0s/images/weather-forecast-core.tar)"
  if [[ "$actual" == "$expected" ]]; then
    log "$ip airgap bundle already complete ($actual bytes)"
    remote "$ip" "rm -f /tmp/weather-forecast-core.tar"
    return 0
  fi
  log "$ip airgap bundle incomplete or missing (remote=$actual expected=$expected)"
  remote "$ip" "rm -f /tmp/weather-forecast-core.tar"
  remote "$ip" "sudo mkdir -p /var/lib/k0s/images && sudo rm -f /var/lib/k0s/images/weather-forecast-core.tar"
  sync_file "$ROOT/.deploy/k0s-images.tar" "$ip" /tmp/weather-forecast-core.tar
  remote "$ip" "sudo mv /tmp/weather-forecast-core.tar /var/lib/k0s/images/weather-forecast-core.tar && sudo chmod 644 /var/lib/k0s/images/weather-forecast-core.tar"
  actual="$(remote_size "$ip" /var/lib/k0s/images/weather-forecast-core.tar)"
  [[ "$actual" == "$expected" ]] || die "$ip airgap install failed: $actual != $expected"
  log "$ip airgap bundle installed ($actual bytes)"
}

install_k0s_binary() {
  local ip="$1"
  local expected actual
  expected="$(stat -c %s "$ROOT/.deploy/k0s")"
  actual="$(remote_size "$ip" /usr/local/bin/k0s)"
  if [[ "$actual" == "$expected" ]]; then
    log "$ip k0s binary already present ($actual bytes)"
    return 0
  fi
  sync_file "$ROOT/.deploy/k0s" "$ip" /tmp/k0s
  remote "$ip" "sudo mv /tmp/k0s /usr/local/bin/k0s && sudo chmod 755 /usr/local/bin/k0s"
  actual="$(remote_size "$ip" /usr/local/bin/k0s)"
  [[ "$actual" == "$expected" ]] || die "$ip k0s binary install failed: $actual != $expected"
  remote "$ip" "/usr/local/bin/k0s version"
  log "$ip k0s binary installed"
}

install_app_images() {
  local ip="$1"
  local archive name expected actual
  remote "$ip" "mkdir -p /tmp/weather-images && sudo mkdir -p /opt/weather-forecast/images"
  for archive in "$ROOT"/.deploy/images/*.tar; do
    name="$(basename "$archive")"
    expected="$(stat -c %s "$archive")"
    actual="$(remote_size "$ip" "/opt/weather-forecast/images/$name")"
    if [[ "$actual" == "$expected" ]]; then
      log "$ip $name already present ($actual bytes)"
      continue
    fi
    sync_file "$archive" "$ip" "/tmp/weather-images/$name"
    remote "$ip" "sudo mv '/tmp/weather-images/$name' '/opt/weather-forecast/images/$name' && sudo chmod 644 '/opt/weather-forecast/images/$name'"
    actual="$(remote_size "$ip" "/opt/weather-forecast/images/$name")"
    [[ "$actual" == "$expected" ]] || die "$ip $name install failed: $actual != $expected"
    log "$ip $name installed ($actual bytes)"
  done
  remote "$ip" "rm -rf /tmp/weather-images"
}

verify_node() {
  local ip="$1"
  log "Verify $ip"
  remote "$ip" "hostname; stat -c '%n %s' /var/lib/k0s/images/weather-forecast-core.tar /usr/local/bin/k0s; ls -lh /opt/weather-forecast/images"
}

[[ -f "$SSH_KEY_PATH" ]] || die "SSH key not found: $SSH_KEY_PATH"
need_file "$ROOT/.deploy/k0s-images.tar"
need_file "$ROOT/.deploy/k0s"
need_file "$ROOT/.deploy/images/weather-forecast-api.tar"
need_file "$ROOT/.deploy/images/weather-forecast-frontend.tar"
need_file "$ROOT/.deploy/images/postgres-15.tar"
need_file "$ROOT/.deploy/images/minio.tar"
need_file "$ROOT/.deploy/images/local-path-provisioner.tar"
need_file "$ROOT/.deploy/images/busybox.tar"

mapfile -t NODES < <(printf '%s\n' "$CONTROL_IP" $WORKER_IPS)

log "Starting artifact sync to: ${NODES[*]}"
log "SSH key: $SSH_KEY_PATH"
log "Jump: USE_JUMP=$USE_JUMP host=$SSH_JUMP_HOST"
log "Log file: $LOG_FILE"

for ip in "${NODES[@]}"; do
  log "Checking SSH to $ip"
  retry remote "$ip" "echo ssh_ok_\$(hostname)"
done

for ip in "${NODES[@]}"; do
  log "===== node $ip ====="
  install_airgap "$ip"
  install_k0s_binary "$ip"
  install_app_images "$ip"
  verify_node "$ip"
done

log "All artifacts copied successfully"
