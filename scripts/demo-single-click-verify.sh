#!/usr/bin/env bash
# Verify single-click demo readiness without deploy/apply/destroy.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

SSH_KEY_PATH="${SSH_KEY_PATH:-/home/eager_beaver/universcity/cloud_project/secrets/anemia-k8s}"
CONTROL_IP="${CONTROL_IP:-192.168.24.34}"
WORKER_IP="${WORKER_IP:-192.168.24.64}"
ENDPOINT="http://${CONTROL_IP}:30080"
LOG_DIR="$ROOT/.deploy/acceptance"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/single-click-verify.log"
: > "$LOG_FILE"

TOOLS_HOME="${WEATHER_TOOLS_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/weather-forecast-tools}"
export PATH="$TOOLS_HOME/bin:$HOME/.local/bin:$PATH"

step() { printf '\n[STEP] %s\n' "$*" | tee -a "$LOG_FILE"; }
ok() { printf '[OK] %s\n' "$*" | tee -a "$LOG_FILE"; }
fail() { printf '[FAIL] %s\n' "$*" | tee -a "$LOG_FILE"; printf '[FAIL] STEP single-click-verify FAILED\n' | tee -a "$LOG_FILE"; exit 1; }

print_cmd() {
  printf '$'
  local arg
  for arg in "$@"; do
    printf ' %q' "$arg"
  done
  printf '\n'
}

run_show() {
  local title="$1"
  shift
  step "$title"
  print_cmd "$@" | tee -a "$LOG_FILE"
  local output rc
  set +e
  output="$("$@" 2>&1)"
  rc=$?
  set -e
  printf '%s\n' "$output" | tee -a "$LOG_FILE"
  [[ "$rc" -eq 0 ]] || fail "$title"
}

step "Verify single-click scripts and state isolation"
run_show "Check deploy entrypoint" grep -n "cmd_deploy()" deploy.sh
run_show "Check NAME_PREFIX state isolation" grep -n 'states/${NAME_PREFIX}.tfstate' deploy.sh
run_show "Check prefix inventory isolation" grep -n 'inventory.${NAME_PREFIX}.ini' deploy.sh
[[ -f scripts/demo-single-click.sh ]] || fail "scripts/demo-single-click.sh missing"
run_show "Check --force leftover cleanup" grep -n -- "--force" scripts/demo-single-click.sh
run_show "Check isolated destroy uses NAME_PREFIX" grep -n "./deploy.sh destroy" scripts/demo-single-click.sh
grep -q 'NAME_PREFIX="$NAME_PREFIX".*deploy.sh destroy\|./deploy.sh destroy' scripts/demo-single-click.sh || fail "Demo wrapper does not destroy leftover prefix via deploy.sh destroy"
grep -q 'Leftover $NAME_PREFIX resources exist' scripts/demo-single-click.sh || fail "Demo wrapper does not stop when leftover resources exist without --force"
grep -q 'Refusing destroy without Terraform state' scripts/demo-single-click.sh || fail "Demo wrapper does not refuse destroy when isolated state is missing"
ok "Single-click scripts are present"

step "Verify live weather-forecast state is still the default cluster"
run_show "Show default Terraform control IP" terraform -chdir=infra/terraform output -raw control_internal_ip
state_ip="$(terraform -chdir=infra/terraform output -raw control_internal_ip)"
[[ "$state_ip" == "$CONTROL_IP" ]] || fail "Default state control IP is $state_ip, expected $CONTROL_IP"
run_show "Show default inventory" cat infra/ansible/inventory.ini
grep -q "weather-forecast-cp" infra/ansible/inventory.ini || fail "Default inventory is not the live weather-forecast stand"
run_show "Confirm default state still names the live control plane" grep -n "weather-forecast-cp" infra/terraform/terraform.tfstate
if [[ -f infra/terraform/states/weather-sc.tfstate ]]; then
  run_show "Show leftover weather-sc state without treating it as a live-stand failure" ls -l infra/terraform/states/weather-sc.tfstate
  ok "Leftover weather-sc state is isolated from the live weather-forecast stand"
fi
ok "Default state still belongs to the live weather-forecast stand"

step "Verify local artifacts from the previous sync"
run_show "List local artifacts" ls -lh .deploy/k0s-images.tar .deploy/k0s .deploy/images
run_show "Stat airgap bundle" stat -c '%n %s bytes' .deploy/k0s-images.tar .deploy/k0s
[[ -s .deploy/k0s-images.tar ]] || fail "Missing .deploy/k0s-images.tar"
[[ -s .deploy/k0s ]] || fail "Missing .deploy/k0s"
ok "Local artifacts present"

step "Verify previous acceptance runs"
for log in 00-verify-artifacts 01-finish-cluster 02-verify-stand; do
  run_show "Read $log PASSED line" grep "STEP ${log} PASSED" ".deploy/acceptance/${log}.log"
done
ok "Previous acceptance scripts passed"

step "Verify known constraints from previous launches"
run_show "Check recover-training memory limit" grep -n "memory: 1536Mi" k8s/cronjobs.yaml
run_show "Check demo wrapper worker flavor" grep -n "WORKER_FLAVOR" scripts/demo-single-click.sh
grep -q 'WORKER_FLAVOR="${WORKER_FLAVOR:-m1.small}"' scripts/demo-single-click.sh || fail "Demo wrapper does not default worker flavor to m1.small"
grep -q 'unset SSH_JUMP_HOST' scripts/demo-single-click.sh || fail "Demo wrapper does not force direct SSH"
grep -q 'weather-forecast' scripts/demo-single-click.sh || fail "Demo wrapper does not refuse the live weather-forecast prefix"
ok "Previous launch constraints are encoded"

step "Verify live stand without redeploy"
SSH_OPTS=(-i "$SSH_KEY_PATH" -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=15 -o ControlPath=none -o BatchMode=yes)
run_show "SSH to live control plane" ssh "${SSH_OPTS[@]}" "ubuntu@${CONTROL_IP}" "hostname"
run_show "Show live nodes" ssh "${SSH_OPTS[@]}" "ubuntu@${CONTROL_IP}" "sudo k0s kubectl get nodes -o wide"
run_show "Show kube-system pods" ssh "${SSH_OPTS[@]}" "ubuntu@${CONTROL_IP}" "sudo k0s kubectl -n kube-system get pods"
run_show "Show live pods PVC jobs" ssh "${SSH_OPTS[@]}" "ubuntu@${CONTROL_IP}" "sudo k0s kubectl -n weather-forecast get pods,pvc,jobs"
run_show "Show active model" ssh "${SSH_OPTS[@]}" "ubuntu@${CONTROL_IP}" "sudo k0s kubectl -n weather-forecast exec postgres-0 -- psql -U weather -d weather -c 'select version_id, is_active from model_versions;'"
run_show "GET /ready" curl -sS -D- "$ENDPOINT/ready"
ready_body="$(curl -sS "$ENDPOINT/ready")"
echo "$ready_body" | grep -q '"model_loaded":true' || fail "Live /ready is not model_loaded=true"
ok "Current stand /ready=200"
DAY="$(python3 - <<'PY'
from datetime import date, timedelta
print((date.today() + timedelta(days=1)).isoformat())
PY
)"
run_show "GET /forecast" curl -sS "$ENDPOINT/forecast?city=Saint%20Petersburg&params=temperature_2m_mean&params=rain_sum&params=temperature_2m&params=rain&start_date=${DAY}&end_date=${DAY}"
forecast_body="$(curl -sS "$ENDPOINT/forecast?city=Saint%20Petersburg&params=temperature_2m_mean&params=rain_sum&params=temperature_2m&params=rain&start_date=${DAY}&end_date=${DAY}")"
python3 - "$forecast_body" <<'PY' || fail "/forecast payload is missing daily or hourly predictions"
import json, sys
payload = json.loads(sys.argv[1]).get("payload") or {}
daily = payload.get("daily") or {}
hourly = payload.get("hourly") or {}
assert daily.get("temperature_2m_mean") and daily.get("rain_sum")
assert len(hourly.get("temperature_2m") or []) == 24
assert len(hourly.get("rain") or []) == 24
PY
ok "/forecast daily+hourly HTTP 200"
ok "Live stand is healthy; no deploy was started"

ok "STEP single-click-verify PASSED"
