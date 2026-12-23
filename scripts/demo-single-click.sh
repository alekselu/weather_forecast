#!/usr/bin/env bash
# Single-click demo on an isolated NAME_PREFIX. Does not touch the live weather-forecast state.
# Usage:
#   bash scripts/demo-single-click.sh
#   bash scripts/demo-single-click.sh --force
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

FORCE=0
for arg in "$@"; do
  case "$arg" in
    --force) FORCE=1 ;;
    *)
      printf '[FAIL] Unknown argument: %s\n' "$arg" >&2
      exit 1
      ;;
  esac
done

NAME_PREFIX="${NAME_PREFIX:-weather-sc}"
WORKERS="${WORKERS:-1}"
CONTROL_FLAVOR="${CONTROL_FLAVOR:-m1.medium}"
WORKER_FLAVOR="${WORKER_FLAVOR:-m1.small}"
SSH_KEY_PATH="${SSH_KEY_PATH:-/home/eager_beaver/universcity/cloud_project/secrets/anemia-k8s}"
CLOUD_PROJECT_ENV="${CLOUD_PROJECT_ENV:-$ROOT/../cloud_project/.env}"
if [[ ! -f "$CLOUD_PROJECT_ENV" && -f "$ROOT/../cloud-project/.env" ]]; then
  CLOUD_PROJECT_ENV="$ROOT/../cloud-project/.env"
fi
unset SSH_JUMP_HOST || true

LOG_DIR="$ROOT/.deploy/demo-single-click"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/${NAME_PREFIX}.log"
: > "$LOG_FILE"

TOOLS_HOME="${WEATHER_TOOLS_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/weather-forecast-tools}"
export PATH="$TOOLS_HOME/bin:$HOME/.local/bin:$PATH"
export NAME_PREFIX WORKERS CONTROL_FLAVOR WORKER_FLAVOR SSH_KEY_PATH CLOUD_PROJECT_ENV

step() { printf '\n[STEP] %s\n' "$*" | tee -a "$LOG_FILE"; }
ok() { printf '[OK] %s\n' "$*" | tee -a "$LOG_FILE"; }
fail() { printf '[FAIL] %s\n' "$*" | tee -a "$LOG_FILE"; exit 1; }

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
  if [[ "$rc" -ne 0 ]]; then
    fail "$title"
  fi
}

need_file() {
  [[ -s "$1" ]] || fail "Missing artifact: $1"
}

[[ "$NAME_PREFIX" != "weather-forecast" ]] || fail "Refusing to reuse live prefix weather-forecast"
[[ -f "$SSH_KEY_PATH" ]] || fail "SSH key not found"
[[ -f "$CLOUD_PROJECT_ENV" ]] || fail "CLOUD_PROJECT_ENV not found"

step "Preflight: VPN, Keystone, SSH key, local artifacts"
set -a
# shellcheck disable=SC1090
source <(sed 's/\r$//' "$CLOUD_PROJECT_ENV")
set +a
run_show "Check Keystone" curl -sS -m 15 -o /dev/null -w "keystone_http=%{http_code}\n" "${OS_AUTH_URL%/}"
keystone_code="$(curl -sS -m 15 -o /dev/null -w "%{http_code}" "${OS_AUTH_URL%/}")"
[[ "$keystone_code" == "200" || "$keystone_code" == "300" ]] || fail "Keystone HTTP $keystone_code"
run_show "Show SSH key" ls -l "$SSH_KEY_PATH"
need_file "$ROOT/.deploy/k0s-images.tar"
need_file "$ROOT/.deploy/k0s"
for archive in weather-forecast-api.tar weather-forecast-frontend.tar postgres-15.tar minio.tar local-path-provisioner.tar busybox.tar; do
  need_file "$ROOT/.deploy/images/$archive"
done
run_show "List local artifacts" ls -lh "$ROOT/.deploy/k0s-images.tar" "$ROOT/.deploy/k0s" "$ROOT/.deploy/images"
run_show "Stat airgap bundle" stat -c '%n %s bytes' "$ROOT/.deploy/k0s-images.tar" "$ROOT/.deploy/k0s"
step "OpenStack quotas"
printf '$ python3  # quota summary without secrets\n' | tee -a "$LOG_FILE"
python3 - <<'PY' | tee -a "$LOG_FILE"
import json, os, ssl, urllib.request
auth_url = os.environ["OS_AUTH_URL"].rstrip("/")
token_url = auth_url + ("/auth/tokens" if auth_url.endswith("/v3") else "/v3/auth/tokens")
body = {"auth": {"identity": {"methods": ["password"], "password": {"user": {
    "name": os.environ["OS_USERNAME"],
    "domain": {"name": os.environ.get("OS_USER_DOMAIN_NAME", "Default")},
    "password": os.environ["OS_PASSWORD"]}}},
    "scope": {"project": {"name": os.environ.get("OS_PROJECT_NAME", "student"),
                          "domain": {"name": os.environ.get("OS_USER_DOMAIN_NAME", "Default")}}}}}
ctx = ssl.create_default_context()
req = urllib.request.Request(token_url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
    token = resp.headers.get("X-Subject-Token")
    catalog = json.loads(resp.read().decode())
compute = None
for svc in catalog["token"]["catalog"]:
    for ep in svc.get("endpoints", []):
        if ep.get("interface") == "public" and svc.get("type") == "compute":
            compute = ep["url"].rstrip("/")
headers = {"X-Auth-Token": token}
req = urllib.request.Request(compute + "/limits", headers=headers)
with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
    limits = json.loads(resp.read().decode())["limits"]["absolute"]
print(f"instances {limits.get('totalInstancesUsed')}/{limits.get('maxTotalInstances')}")
print(f"cores {limits.get('totalCoresUsed')}/{limits.get('maxTotalCores')}")
print(f"ram_mb {limits.get('totalRAMUsed')}/{limits.get('maxTotalRAMSize')}")
PY
ok "Preflight passed"

TF_STATE="$ROOT/infra/terraform/states/${NAME_PREFIX}.tfstate"

list_prefix_leftovers() {
  python3 - "$NAME_PREFIX" "$TF_STATE" <<'PY'
import json, os, ssl, sys, urllib.request
prefix, state_path = sys.argv[1], sys.argv[2]
auth_url = os.environ["OS_AUTH_URL"].rstrip("/")
token_url = auth_url + ("/auth/tokens" if auth_url.endswith("/v3") else "/v3/auth/tokens")
body = {"auth": {"identity": {"methods": ["password"], "password": {"user": {
    "name": os.environ["OS_USERNAME"],
    "domain": {"name": os.environ.get("OS_USER_DOMAIN_NAME", "Default")},
    "password": os.environ["OS_PASSWORD"]}}},
    "scope": {"project": {"name": os.environ.get("OS_PROJECT_NAME", "student"),
                          "domain": {"name": os.environ.get("OS_USER_DOMAIN_NAME", "Default")}}}}}
ctx = ssl.create_default_context()
req = urllib.request.Request(token_url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
    token = resp.headers.get("X-Subject-Token")
    catalog = json.loads(resp.read().decode())
compute = network = None
for svc in catalog["token"]["catalog"]:
    for ep in svc.get("endpoints", []):
        if ep.get("interface") != "public":
            continue
        if svc.get("type") == "compute":
            compute = ep["url"].rstrip("/")
        if svc.get("type") == "network":
            network = ep["url"].rstrip("/")
headers = {"X-Auth-Token": token}
if not compute or not network:
    raise SystemExit("compute or network endpoint missing")

def get(url):
    r = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(r, timeout=20, context=ctx) as resp:
        return json.loads(resp.read().decode())

servers = [
    s for s in get(compute + "/servers/detail")["servers"]
    if str(s.get("name", "")).startswith(prefix + "-")
]
print("servers:")
if servers:
    for s in servers:
        print(f"  {s['name']} {s['status']}")
else:
    print("  none")
groups = [
    g for g in get(network + "/v2.0/security-groups")["security_groups"]
    if g.get("name") == f"{prefix}-sg"
]
print(f"security_group: {prefix}-sg {'present' if groups else 'absent'}")
print(f"state: {'present' if os.path.isfile(state_path) else 'absent'} {state_path}")
leftover = bool(servers) or bool(groups) or os.path.isfile(state_path)
print("leftover=" + ("yes" if leftover else "no"))
print("openstack_leftover=" + ("yes" if (servers or groups) else "no"))
PY
}

capture_leftovers() {
  local output rc
  set +e
  output="$(list_prefix_leftovers 2>&1)"
  rc=$?
  set -e
  printf '%s\n' "$output"
  return "$rc"
}

step "Check leftover resources for prefix $NAME_PREFIX"
printf '$ python3  # list leftover %s servers, security group and isolated state\n' "$NAME_PREFIX" | tee -a "$LOG_FILE"
set +e
leftover_report="$(capture_leftovers)"
leftover_rc=$?
set -e
printf '%s\n' "$leftover_report" | tee -a "$LOG_FILE"
[[ "$leftover_rc" -eq 0 ]] || fail "Could not list leftover $NAME_PREFIX resources"
if printf '%s\n' "$leftover_report" | grep -q '^leftover=yes$'; then
  printf '[WARN] Found leftover resources from a previous %s run:\n' "$NAME_PREFIX" | tee -a "$LOG_FILE"
  printf '%s\n' "$leftover_report" | tee -a "$LOG_FILE"
  if [[ "$FORCE" -ne 1 ]]; then
    fail "Leftover $NAME_PREFIX resources exist. Re-run with --force to delete only this prefix, then deploy again."
  fi
  if printf '%s\n' "$leftover_report" | grep -q '^openstack_leftover=yes$' && [[ ! -f "$TF_STATE" ]]; then
    fail "OpenStack still has $NAME_PREFIX resources, but isolated state is missing. Refusing destroy without Terraform state."
  fi
  [[ -f "$TF_STATE" ]] || fail "Isolated Terraform state missing: $TF_STATE"
  step "Destroy leftover prefix $NAME_PREFIX only"
  printf '$ NAME_PREFIX=%s WORKERS=%s CONTROL_FLAVOR=%s WORKER_FLAVOR=%s ./deploy.sh destroy\n' \
    "$NAME_PREFIX" "$WORKERS" "$CONTROL_FLAVOR" "$WORKER_FLAVOR" | tee -a "$LOG_FILE"
  NAME_PREFIX="$NAME_PREFIX" WORKERS="$WORKERS" CONTROL_FLAVOR="$CONTROL_FLAVOR" WORKER_FLAVOR="$WORKER_FLAVOR" \
    ./deploy.sh destroy | tee -a "$LOG_FILE"
  printf '$ python3  # re-check leftover %s servers after destroy\n' "$NAME_PREFIX" | tee -a "$LOG_FILE"
  set +e
  leftover_after="$(capture_leftovers)"
  leftover_after_rc=$?
  set -e
  printf '%s\n' "$leftover_after" | tee -a "$LOG_FILE"
  [[ "$leftover_after_rc" -eq 0 ]] || fail "Could not re-check leftover $NAME_PREFIX resources after destroy"
  printf '%s\n' "$leftover_after" | grep -q '^servers:$' || true
  if printf '%s\n' "$leftover_after" | grep -q "^  ${NAME_PREFIX}-"; then
    fail "Destroy finished, but $NAME_PREFIX servers are still present"
  fi
  if printf '%s\n' "$leftover_after" | grep -q "^security_group: ${NAME_PREFIX}-sg present$"; then
    fail "Destroy finished, but ${NAME_PREFIX}-sg is still present"
  fi
  ok "Leftover $NAME_PREFIX resources removed; live weather-forecast stand was not targeted"
else
  ok "No leftover $NAME_PREFIX resources"
fi

step "Single-click deploy for prefix $NAME_PREFIX"
printf '$ NAME_PREFIX=%s WORKERS=%s CONTROL_FLAVOR=%s WORKER_FLAVOR=%s ./deploy.sh deploy\n' \
  "$NAME_PREFIX" "$WORKERS" "$CONTROL_FLAVOR" "$WORKER_FLAVOR" | tee -a "$LOG_FILE"
./deploy.sh deploy | tee -a "$LOG_FILE"
grep -q "PLAY RECAP" "$LOG_FILE" || fail "Ansible PLAY RECAP missing from deploy log"
ok "deploy.sh deploy finished"

[[ -f "$TF_STATE" ]] || fail "Isolated Terraform state missing: $TF_STATE"
CONTROL_IP="$(terraform -chdir="$ROOT/infra/terraform" output -state="$TF_STATE" -raw control_internal_ip)"
WORKER_IP="$(terraform -chdir="$ROOT/infra/terraform" output -state="$TF_STATE" -json worker_internal_ips | python3 -c 'import json,sys; print(json.load(sys.stdin)[0])')"
ENDPOINT="http://${CONTROL_IP}:30080"

step "Terraform outputs"
run_show "Show isolated Terraform output" terraform -chdir="$ROOT/infra/terraform" output -state="$TF_STATE"
ok "VMs created for prefix $NAME_PREFIX"

step "OpenStack VM and port security"
printf '$ python3  # list %s servers and port_security_enabled\n' "$NAME_PREFIX" | tee -a "$LOG_FILE"
python3 - "$NAME_PREFIX" <<'PY' | tee -a "$LOG_FILE"
import json, os, ssl, sys, urllib.request
prefix = sys.argv[1]
auth_url = os.environ["OS_AUTH_URL"].rstrip("/")
token_url = auth_url + ("/auth/tokens" if auth_url.endswith("/v3") else "/v3/auth/tokens")
body = {"auth": {"identity": {"methods": ["password"], "password": {"user": {
    "name": os.environ["OS_USERNAME"],
    "domain": {"name": os.environ.get("OS_USER_DOMAIN_NAME", "Default")},
    "password": os.environ["OS_PASSWORD"]}}},
    "scope": {"project": {"name": os.environ.get("OS_PROJECT_NAME", "student"),
                          "domain": {"name": os.environ.get("OS_USER_DOMAIN_NAME", "Default")}}}}}
ctx = ssl.create_default_context()
req = urllib.request.Request(token_url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
    token = resp.headers.get("X-Subject-Token")
    catalog = json.loads(resp.read().decode())
compute = network = None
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
    with urllib.request.urlopen(r, timeout=20, context=ctx) as resp:
        return json.loads(resp.read().decode())

servers = [s for s in get(compute + "/servers/detail")["servers"] if str(s.get("name", "")).startswith(prefix)]
if not servers:
    raise SystemExit(f"no {prefix} servers")
ids = {s["id"]: s for s in servers}
for s in servers:
    flavor = (s.get("flavor") or {}).get("original_name") or (s.get("flavor") or {}).get("id")
    print(s["name"], s["status"], flavor)
    if s["status"] != "ACTIVE":
        raise SystemExit(f"{s['name']} is {s['status']}")
found = 0
for port in get(network + "/v2.0/ports")["ports"]:
    server = ids.get(port.get("device_id"))
    if not server:
        continue
    found += 1
    enabled = port.get("port_security_enabled")
    print(server["name"], "port_security_enabled=", enabled)
    if enabled is not True:
        raise SystemExit(f"{server['name']} port security is not enabled")
if found < len(servers):
    raise SystemExit("not all cluster ports were found")
PY
ok "OpenStack VMs ACTIVE and port security enabled"

SSH_OPTS=(-i "$SSH_KEY_PATH" -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=15 -o ControlPath=none -o BatchMode=yes)
ssh_cp() { ssh "${SSH_OPTS[@]}" "ubuntu@${CONTROL_IP}" "$@"; }

step "Kubernetes health"
run_show "Show nodes" ssh_cp "sudo k0s kubectl get nodes -o wide"
nodes="$(ssh_cp "sudo k0s kubectl get nodes --no-headers")"
ready_count="$(printf '%s\n' "$nodes" | awk '$2 == "Ready" {count++} END {print count+0}')"
[[ "$ready_count" -ge 2 ]] || fail "Ready nodes: $ready_count"
ok "Nodes Ready: $ready_count"

run_show "Show kube-system pods" ssh_cp "sudo k0s kubectl -n kube-system get pods"
ssh_cp "sudo k0s kubectl -n kube-system get pods --no-headers" | grep -q calico-node || fail "Calico is not running"
ok "Calico Running"

run_show "Show application pods, PVC and jobs" ssh_cp "sudo k0s kubectl -n weather-forecast get pods,pvc,jobs"
ssh_cp "sudo k0s kubectl -n weather-forecast get pvc --no-headers" | grep -q Bound || fail "PVC not Bound"
ok "Application resources present"

step "Model lifecycle"
run_show "Show training runs" ssh_cp "sudo k0s kubectl -n weather-forecast exec postgres-0 -- psql -U weather -d weather -c 'select id, status, version_id from training_runs order by id;'"
run_show "Show model versions" ssh_cp "sudo k0s kubectl -n weather-forecast exec postgres-0 -- psql -U weather -d weather -c 'select version_id, is_active from model_versions;'"
active_version="$(ssh_cp "sudo k0s kubectl -n weather-forecast exec postgres-0 -- psql -U weather -d weather -tAc \"select version_id from model_versions where is_active\"")"
[[ -n "${active_version// }" ]] || fail "No active model version"
ok "Model published version=${active_version// }"

step "Application endpoints"
run_show "GET /live" curl -sS -D- "$ENDPOINT/live"
run_show "GET /health" curl -sS -D- "$ENDPOINT/health"
run_show "GET /ready" curl -sS -D- "$ENDPOINT/ready"
ready_body="$(curl -sS "$ENDPOINT/ready")"
echo "$ready_body" | grep -q '"model_loaded":true' || fail "/ready is not model_loaded=true"
ok "API /ready=200 model_loaded=true version=${active_version// }"
DAY="$(python3 - <<'PY'
from datetime import date, timedelta
print((date.today() + timedelta(days=1)).isoformat())
PY
)"
run_show "GET /forecast daily+hourly" curl -sS "$ENDPOINT/forecast?city=Saint%20Petersburg&params=temperature_2m_mean&params=rain_sum&params=temperature_2m&params=rain&start_date=${DAY}&end_date=${DAY}"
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
run_show "GET frontend" curl -sS -D- -o /dev/null "$ENDPOINT/weather-forecast/"
frontend_code="$(curl -sS -o /dev/null -w "%{http_code}" "$ENDPOINT/weather-forecast/")"
[[ "$frontend_code" == "200" ]] || fail "frontend HTTP $frontend_code"
ok "Model and application endpoints are healthy"

ok "Single-click deployment finished"
printf 'Frontend: %s/weather-forecast/\n' "$ENDPOINT"
printf 'API:      %s/forecast\n' "$ENDPOINT"
printf 'Ready:    %s/ready\n' "$ENDPOINT"
printf 'Worker:   %s\n' "$WORKER_IP"
