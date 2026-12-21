#!/usr/bin/env bash
# Re-run update and confirm PVC, DB rows and model version are preserved.
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
acceptance_init "03-redeploy-preserve"

require_cmd ssh
require_cmd curl
require_cmd python3
require_control_ssh
ready_is_ok || fail "Stand is not ready before update"

snapshot() {
  local prefix="$1"
  kubectl_cp "-n weather-forecast get pvc -o jsonpath='{range .items[*]}{.metadata.name}{\" \"}{.spec.volumeName}{\"\\n\"}{end}'" > "/tmp/weather-${prefix}-pvc.txt"
  ssh_cp "sudo k0s kubectl -n weather-forecast exec postgres-0 -- psql -U weather -d weather -tAc \"select count(*) from weather_daily\"" > "/tmp/weather-${prefix}-daily.txt"
  ssh_cp "sudo k0s kubectl -n weather-forecast exec postgres-0 -- psql -U weather -d weather -tAc \"select count(*) from weather_hourly\"" > "/tmp/weather-${prefix}-hourly.txt"
  http_code "$ENDPOINT/ready" >/dev/null
  json_field model_version > "/tmp/weather-${prefix}-version.txt"
  log "$prefix PVC:"
  cat "/tmp/weather-${prefix}-pvc.txt" | tee -a "$LOG_FILE"
  log "$prefix weather_daily=$(tr -d '[:space:]' < /tmp/weather-${prefix}-daily.txt) weather_hourly=$(tr -d '[:space:]' < /tmp/weather-${prefix}-hourly.txt) model_version=$(tr -d '[:space:]' < /tmp/weather-${prefix}-version.txt)"
}

check "Capture baseline PVC, row counts and model version"
snapshot before
before_daily="$(tr -d '[:space:]' < /tmp/weather-before-daily.txt)"
before_hourly="$(tr -d '[:space:]' < /tmp/weather-before-hourly.txt)"
before_version="$(tr -d '[:space:]' < /tmp/weather-before-version.txt)"
[[ -n "$before_version" ]] || fail "Active model_version is empty before update"
[[ "$before_daily" =~ ^[0-9]+$ ]] || fail "Could not read weather_daily count"
ok "Baseline captured"

check "Run ./deploy.sh update without SSH jump"
export PATH="$HOME/.local/share/weather-forecast-tools/bin:$HOME/.local/bin:$PATH"
export CLOUD_PROJECT_ENV SSH_KEY_PATH
unset SSH_JUMP_HOST || true
./deploy.sh update | tee -a "$LOG_FILE"
ok "deploy.sh update finished"

refresh_cluster_ips
require_control_ssh
wait_until 600 10 "/ready returns 200 after update" ready_is_ok

check "Compare PVC, row counts and model version"
snapshot after
if ! cmp -s /tmp/weather-before-pvc.txt /tmp/weather-after-pvc.txt; then
  fail "PVC names/volumes changed after update"
fi
after_daily="$(tr -d '[:space:]' < /tmp/weather-after-daily.txt)"
after_hourly="$(tr -d '[:space:]' < /tmp/weather-after-hourly.txt)"
after_version="$(tr -d '[:space:]' < /tmp/weather-after-version.txt)"
[[ "$after_daily" == "$before_daily" ]] || fail "weather_daily count changed: $before_daily -> $after_daily"
[[ "$after_hourly" -ge "$before_hourly" ]] || fail "weather_hourly count decreased: $before_hourly -> $after_hourly"
[[ -n "$after_version" ]] || fail "model_version empty after update"
ok "PVC and weather_daily preserved; model_version=$after_version"
pass_step
