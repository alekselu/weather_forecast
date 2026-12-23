#!/usr/bin/env bash
# Add a worker through Terraform/Ansible and verify training placement.
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
acceptance_init "04-scale-worker"

require_cmd ssh
require_cmd curl
require_cmd python3
require_cmd terraform
require_control_ssh
ready_is_ok || fail "Stand is not ready before scale"

before_nodes="$(kubectl_cp "get nodes --no-headers" | awk '{print $1}' | sort)"
before_count="$(echo "$before_nodes" | grep -c . || true)"
log "Nodes before scale:"
printf '%s\n' "$before_nodes" | tee -a "$LOG_FILE"
[[ "$before_count" -ge 2 ]] || fail "Expected at least 2 nodes before scale, got $before_count"

check "Run WORKERS=2 WORKER_FLAVOR=m1.small ./deploy.sh scale"
export PATH="$HOME/.local/share/weather-forecast-tools/bin:$HOME/.local/bin:$PATH"
export CLOUD_PROJECT_ENV SSH_KEY_PATH
unset SSH_JUMP_HOST || true
set +e
WORKERS=2 WORKER_FLAVOR="${WORKER_FLAVOR:-m1.small}" CONTROL_FLAVOR="${CONTROL_FLAVOR:-m1.medium}" ./deploy.sh scale | tee -a "$LOG_FILE"
scale_rc=${PIPESTATUS[0]}
set -e
if [[ "$scale_rc" -ne 0 ]]; then
  log "scale exited with $scale_rc"
  python3 - "$CLOUD_PROJECT_ENV" <<'PY' | tee -a "$LOG_FILE" || true
import json, ssl, sys, urllib.request
from pathlib import Path

def load_env(path):
    vals = {}
    for line in Path(path).read_text().splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        vals[k.strip()] = v.strip().strip('"').strip("'")
    return vals

env = load_env(sys.argv[1])
auth_url = env["OS_AUTH_URL"].rstrip("/")
token_url = auth_url + ("/auth/tokens" if auth_url.endswith("/v3") else "/v3/auth/tokens")
body = {"auth": {"identity": {"methods": ["password"], "password": {"user": {
    "name": env["OS_USERNAME"],
    "domain": {"name": env.get("OS_USER_DOMAIN_NAME", "Default")},
    "password": env["OS_PASSWORD"],
}}}, "scope": {"project": {"name": env.get("OS_PROJECT_NAME", "student"),
                          "domain": {"name": env.get("OS_USER_DOMAIN_NAME", "Default")}}}}}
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

def get(url):
    r = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(r, timeout=20, context=ctx) as resp:
        return json.loads(resp.read().decode())

limits = get(compute + "/limits")["limits"]["absolute"]
print("quota instances", limits.get("totalInstancesUsed"), "/", limits.get("maxTotalInstances"))
print("quota cores", limits.get("totalCoresUsed"), "/", limits.get("maxTotalCores"))
print("quota ram_mb", limits.get("totalRAMUsed"), "/", limits.get("maxTotalRAMSize"))
for server in get(compute + "/servers/detail")["servers"]:
    if str(server.get("name", "")).startswith("weather-forecast"):
        fault = (server.get("fault") or {}).get("message")
        print(server.get("name"), server.get("status"), "fault=", fault)
PY
  fail "deploy.sh scale failed"
fi
ok "deploy.sh scale finished"

refresh_cluster_ips
require_control_ssh
ready_node_count() {
  kubectl_cp "get nodes --no-headers" | awk '$2 == "Ready" {c++} END {print c+0}'
}

more_ready_nodes() {
  local count
  count="$(ready_node_count)"
  [[ "$count" -gt "$before_count" ]]
}

check "A new node joined and is Ready"
wait_until 600 10 "cluster has more Ready nodes than before scale" more_ready_nodes
after_nodes="$(kubectl_cp "get nodes --no-headers")"
printf '%s\n' "$after_nodes" | tee -a "$LOG_FILE"
new_node="$(comm -13 <(printf '%s\n' "$before_nodes") <(echo "$after_nodes" | awk '{print $1}' | sort) | head -1)"
[[ -n "$new_node" ]] || fail "Could not identify the new node"
ok "New node: $new_node"

check "Verify artifacts on existing nodes; do not copy or recreate VMs"
for ip in "$CONTROL_IP" $WORKER_IPS; do
  verify_node_artifacts "$ip"
done
ok "Existing node artifacts verified"

check "POST /retrain"
retrain_code="$(curl -sS -m 30 -o /tmp/weather-acceptance-body.txt -w '%{http_code}' -X POST "$ENDPOINT/retrain" || true)"
[[ "$retrain_code" == "200" ]] || fail "/retrain HTTP $retrain_code body=$(http_body)"
retrain_status="$(json_field status)"
[[ "$retrain_status" == "started" || "$retrain_status" == "already_running" ]] || fail "Unexpected /retrain status: $retrain_status"
ok "/retrain status=$retrain_status"

training_finished() {
  ready_is_ok || return 1
  local running
  running="$(kubectl_cp "-n weather-forecast get jobs --no-headers" | awk '/weather-train/ && $2 != "Complete" {print $1}')"
  [[ -z "$running" ]]
}

wait_until 7200 20 "training finished and /ready is 200" training_finished

check "Training pods were scheduled on the new node"
placement="$(kubectl_cp "-n weather-forecast get pods -l app=weather-train -o custom-columns=NAME:.metadata.name,NODE:.spec.nodeName --no-headers")"
printf '%s\n' "$placement" | tee -a "$LOG_FILE"
echo "$placement" | grep -q "$new_node" || fail "No weather-train pods ran on new node $new_node"
ok "Training pods appeared on $new_node"
pass_step
