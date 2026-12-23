#!/usr/bin/env bash
# Verify OpenStack networking, Calico, PVCs and forecast API.
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
acceptance_init "02-verify-stand"

require_cmd ssh
require_cmd curl
require_cmd python3
require_control_ssh

check "All nodes Ready"
nodes_out="$(kubectl_cp "get nodes --no-headers")"
printf '%s\n' "$nodes_out" | tee -a "$LOG_FILE"
echo "$nodes_out" | grep -q " Ready " || fail "No Ready nodes"
not_ready="$(echo "$nodes_out" | awk '$2 != "Ready" {print $1}')"
[[ -z "$not_ready" ]] || fail "Nodes not Ready: $not_ready"
ok "Nodes Ready"

check "Calico pods Running and kube-router absent"
kube_sys="$(kubectl_cp "-n kube-system get pods --no-headers")"
printf '%s\n' "$kube_sys" | tee -a "$LOG_FILE"
echo "$kube_sys" | grep -q "calico-node" || fail "calico-node pods not found"
echo "$kube_sys" | grep -q "calico-kube-controllers" || fail "calico-kube-controllers not found"
if echo "$kube_sys" | grep -qi "kube-router"; then
  fail "kube-router is still present"
fi
calico_bad="$(echo "$kube_sys" | awk '/calico/ && $3 != "Running" {print $1 ":" $3}')"
[[ -z "$calico_bad" ]] || fail "Calico pods not Running: $calico_bad"
ok "Calico is the active CNI"

check "Node artifacts still present, complete and intact"
for ip in "$CONTROL_IP" $WORKER_IPS; do
  verify_node_artifacts "$ip"
done
ok "Node artifacts verified"

check "Neutron port security enabled on weather-forecast ports"
[[ -f "$CLOUD_PROJECT_ENV" ]] || fail "Cloud env not found: $CLOUD_PROJECT_ENV"
python3 - "$CLOUD_PROJECT_ENV" <<'PY' | tee -a "$LOG_FILE"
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

servers = [s for s in get(compute + "/servers/detail")["servers"] if str(s.get("name", "")).startswith("weather-forecast")]
if not servers:
    raise SystemExit("no weather-forecast servers")
ids = {s["id"]: s["name"] for s in servers}
ports = get(network + "/v2.0/ports")["ports"]
found = 0
for port in ports:
    name = ids.get(port.get("device_id"))
    if not name:
        continue
    found += 1
    enabled = port.get("port_security_enabled")
    print(f"{name} port_security_enabled={enabled}")
    if enabled is not True:
        raise SystemExit(f"{name} port security is not enabled")
if found < len(servers):
    raise SystemExit("not all weather-forecast ports were found")
PY
[[ $? -eq 0 ]] || fail "Neutron port security check failed"
ok "Neutron port security is enabled"

check "PVC Bound"
pvc_out="$(kubectl_cp "-n weather-forecast get pvc --no-headers")"
printf '%s\n' "$pvc_out" | tee -a "$LOG_FILE"
echo "$pvc_out" | grep -q postgres-data || fail "postgres PVC missing"
echo "$pvc_out" | grep -q minio-data || fail "minio PVC missing"
pvc_bad="$(echo "$pvc_out" | awk '$2 != "Bound" {print $1 ":" $2}')"
[[ -z "$pvc_bad" ]] || fail "PVC not Bound: $pvc_bad"
ok "PVC Bound"

check "Frontend HTTP 200"
front_code="$(http_code "$ENDPOINT/weather-forecast/")"
[[ "$front_code" == "200" ]] || fail "frontend HTTP $front_code"
ok "Frontend HTTP 200"

check "/ready is 200 with model_loaded=true"
ready_is_ok || fail "/ready is not ready: HTTP $(http_code "$ENDPOINT/ready") body=$(http_body)"
ok "/ready is healthy"

check "/forecast daily+hourly"
fc_code="$(http_code "$(forecast_url)")"
[[ "$fc_code" == "200" ]] || fail "/forecast HTTP $fc_code body=$(http_body)"
python3 - <<'PY' || fail "/forecast payload is missing daily or hourly predictions"
import json
data = json.loads(open("/tmp/weather-acceptance-body.txt", encoding="utf-8").read())
payload = data.get("payload") or data
daily = payload.get("daily") or {}
hourly = payload.get("hourly") or {}
if not daily.get("temperature_2m_mean") or not daily.get("rain_sum"):
    raise SystemExit("daily payload missing requested daily params")
if not hourly.get("temperature_2m") or not hourly.get("rain"):
    raise SystemExit("hourly payload missing requested hourly params")
print("daily_keys", sorted(daily)[:8])
print("hourly_keys", sorted(hourly)[:8])
print("daily_len", {k: len(v) for k, v in daily.items()})
print("hourly_len", {k: len(v) for k, v in hourly.items()})
PY
ok "/forecast returned daily and hourly data"
pass_step
