#!/usr/bin/env bash
# Shared helpers for manual acceptance scripts.
# shellcheck disable=SC2034

acceptance_init() {
  STEP_NAME="$1"
  ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
  cd "$ROOT"
  mkdir -p "$ROOT/.deploy/acceptance"
  LOG_FILE="$ROOT/.deploy/acceptance/${STEP_NAME}.log"
  : > "$LOG_FILE"

  SSH_KEY_PATH="${SSH_KEY_PATH:-/home/eager_beaver/universcity/cloud_project/secrets/anemia-k8s}"
  SSH_USER="${SSH_USER:-ubuntu}"
  CLOUD_PROJECT_ENV="${CLOUD_PROJECT_ENV:-$ROOT/../cloud_project/.env}"
  if [[ ! -f "$CLOUD_PROJECT_ENV" && -f "$ROOT/../cloud-project/.env" ]]; then
    CLOUD_PROJECT_ENV="$ROOT/../cloud-project/.env"
  fi
  export CLOUD_PROJECT_ENV SSH_KEY_PATH
  unset SSH_JUMP_HOST || true

  CONTROL_IP="${CONTROL_IP:-}"
  WORKER_IPS="${WORKER_IPS:-}"
  refresh_cluster_ips

  SSH_OPTS=(
    -i "$SSH_KEY_PATH"
    -o IdentitiesOnly=yes
    -o StrictHostKeyChecking=accept-new
    -o ConnectTimeout=15
    -o ServerAliveInterval=15
    -o ControlPath=none
    -o BatchMode=yes
  )
}

log() {
  local line
  line="[$(date '+%Y-%m-%d %H:%M:%S')] $*"
  printf '%s\n' "$line" | tee -a "$LOG_FILE"
}

check() {
  log "[CHECK] $*"
}

ok() {
  log "[OK] $*"
}

fail() {
  log "[FAIL] $*"
  log "STEP ${STEP_NAME} FAILED"
  exit 1
}

pass_step() {
  log "[OK] STEP ${STEP_NAME} PASSED"
  exit 0
}

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || fail "Required command is missing: $1"
}

refresh_cluster_ips() {
  if command -v terraform >/dev/null 2>&1 && [[ -f "$ROOT/infra/terraform/terraform.tfstate" ]]; then
    local tf_control tf_workers
    tf_control="$(terraform -chdir="$ROOT/infra/terraform" output -raw control_internal_ip 2>/dev/null || true)"
    tf_workers="$(terraform -chdir="$ROOT/infra/terraform" output -json worker_internal_ips 2>/dev/null | python3 -c 'import json,sys
try:
    print(" ".join(json.load(sys.stdin)))
except Exception:
    print("")
' || true)"
    [[ -n "$tf_control" ]] && CONTROL_IP="$tf_control"
    [[ -n "$tf_workers" ]] && WORKER_IPS="$tf_workers"
  fi
  CONTROL_IP="${CONTROL_IP:-192.168.24.34}"
  WORKER_IPS="${WORKER_IPS:-192.168.24.64}"
  ENDPOINT="http://${CONTROL_IP}:30080"
}

ssh_node() {
  local ip="$1"
  shift
  ssh "${SSH_OPTS[@]}" "$SSH_USER@$ip" "$@"
}

ssh_cp() {
  ssh_node "$CONTROL_IP" "$@"
}

kubectl_cp() {
  ssh_cp "sudo k0s kubectl $*"
}

http_code() {
  local url="$1"
  curl -sS -m 20 -o /tmp/weather-acceptance-body.txt -w '%{http_code}' "$url" || true
}

http_body() {
  cat /tmp/weather-acceptance-body.txt 2>/dev/null || true
}

json_field() {
  local field="$1"
  python3 - "$field" <<'PY'
import json, sys
field = sys.argv[1]
raw = open("/tmp/weather-acceptance-body.txt", encoding="utf-8").read()
data = json.loads(raw)
cur = data
for part in field.split("."):
    if isinstance(cur, dict):
        cur = cur.get(part)
    else:
        cur = None
        break
if cur is None:
    print("")
elif isinstance(cur, bool):
    print("true" if cur else "false")
else:
    print(cur)
PY
}

wait_until() {
  local timeout="$1"
  local interval="$2"
  local desc="$3"
  shift 3
  local elapsed=0
  check "$desc (timeout ${timeout}s)"
  while (( elapsed < timeout )); do
    if "$@"; then
      ok "$desc"
      return 0
    fi
    sleep "$interval"
    elapsed=$((elapsed + interval))
    log "  waiting ${elapsed}/${timeout}s: $desc"
  done
  fail "$desc"
}

require_ssh_key() {
  [[ -f "$SSH_KEY_PATH" ]] || fail "SSH key not found: $SSH_KEY_PATH"
}

require_ssh() {
  local ip="$1"
  check "SSH to $ip"
  if ssh_node "$ip" "echo ssh_ok_\$(hostname)" >>"$LOG_FILE" 2>&1; then
    ok "SSH to $ip"
  else
    fail "SSH to $ip failed. Connect OpenVPN and check that $ip is reachable."
  fi
}

require_control_ssh() {
  require_ssh_key
  require_ssh "$CONTROL_IP"
}

k0s_installed() {
  ssh_cp "test -f /etc/systemd/system/k0scontroller.service"
}

ansible_running() {
  pgrep -f "ansible-playbook .*infra/ansible/site.yml" >/dev/null 2>&1
}

job_status() {
  local job="$1"
  local raw
  raw="$(kubectl_cp "-n weather-forecast get job $job -o json" 2>/dev/null || true)"
  if [[ -z "$raw" || "$raw" == missing* ]]; then
    echo "missing"
    return 0
  fi
  printf '%s' "$raw" | python3 -c '
import json, sys
data = json.load(sys.stdin)
status = data.get("status") or {}
print(int(status.get("succeeded") or 0), int(status.get("failed") or 0), int(status.get("active") or 0))
'
}

ready_is_ok() {
  local code
  code="$(http_code "$ENDPOINT/ready")"
  [[ "$code" == "200" ]] || return 1
  [[ "$(json_field model_loaded)" == "true" ]]
}

dump_bootstrap_diagnostics() {
  log "----- bootstrap diagnostics -----"
  kubectl_cp "-n weather-forecast get jobs,pods" | tee -a "$LOG_FILE" || true
  kubectl_cp "-n weather-forecast logs job/bootstrap --tail=120" | tee -a "$LOG_FILE" || true
  kubectl_cp "-n weather-forecast get pods -l app=api -o wide" | tee -a "$LOG_FILE" || true
}

local_sha256() {
  sha256sum "$1" | awk '{print $1}'
}

remote_file_report() {
  local ip="$1"
  local path="$2"
  ssh_node "$ip" "if [[ -f '$path' ]]; then stat -c '%s' '$path'; sha256sum '$path' | awk '{print \$1}'; else echo MISSING; echo MISSING; fi"
}

verify_remote_matches_local() {
  local ip="$1"
  local local_path="$2"
  local remote_path="$3"
  local expected_size expected_sha remote_size remote_sha
  [[ -f "$local_path" ]] || fail "Local artifact missing: $local_path"
  expected_size="$(stat -c %s "$local_path")"
  expected_sha="$(local_sha256 "$local_path")"
  mapfile -t remote_info < <(remote_file_report "$ip" "$remote_path")
  remote_size="${remote_info[0]:-MISSING}"
  remote_sha="${remote_info[1]:-MISSING}"
  check "$ip $remote_path exists, size=$expected_size, sha256 matches local"
  [[ "$remote_size" != "MISSING" ]] || fail "$ip missing $remote_path"
  [[ "$remote_size" == "$expected_size" ]] || fail "$ip $remote_path size $remote_size != $expected_size"
  [[ "$remote_sha" == "$expected_sha" ]] || fail "$ip $remote_path sha256 $remote_sha != $expected_sha"
  if [[ "$remote_path" == *.tar ]]; then
    ssh_node "$ip" "tar -tf '$remote_path' >/dev/null" || fail "$ip $remote_path is not a readable tar archive"
  fi
  ok "$ip $remote_path complete and intact"
}

verify_node_artifacts() {
  local ip="$1"
  local archive name
  require_ssh "$ip"
  verify_remote_matches_local "$ip" "$ROOT/.deploy/k0s-images.tar" /var/lib/k0s/images/weather-forecast-core.tar
  verify_remote_matches_local "$ip" "$ROOT/.deploy/k0s" /usr/local/bin/k0s
  for archive in "$ROOT"/.deploy/images/*.tar; do
    name="$(basename "$archive")"
    verify_remote_matches_local "$ip" "$archive" "/opt/weather-forecast/images/$name"
  done
}

forecast_url() {
  local day
  day="$(python3 - <<'PY'
from datetime import date, timedelta
print((date.today() + timedelta(days=1)).isoformat())
PY
)"
  printf '%s/forecast?city=Saint%%20Petersburg&params=temperature_2m_mean&params=rain_sum&params=temperature_2m&params=rain&start_date=%s&end_date=%s' "$ENDPOINT" "$day" "$day"
}
