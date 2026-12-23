#!/usr/bin/env bash
# Verify the already deployed cluster, bootstrap Job and /ready.
# Does not run Ansible, copy images or recreate VMs.
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
acceptance_init "01-finish-cluster"

require_cmd ssh
require_cmd curl
require_cmd python3
require_cmd sha256sum
require_control_ssh

check "Images already on VMs: verify only, do not copy or recreate nodes"
for ip in "$CONTROL_IP" $WORKER_IPS; do
  verify_node_artifacts "$ip"
done
ok "All node artifacts are present, complete and intact"

check "k0s controller is installed on the live stand"
k0s_installed || fail "k0s controller is not installed. This acceptance path does not deploy the cluster."
ok "k0s controller is already installed"

check "Kubernetes nodes are Ready"
nodes_out="$(kubectl_cp "get nodes --no-headers")"
printf '%s\n' "$nodes_out" | tee -a "$LOG_FILE"
echo "$nodes_out" | grep -q " Ready " || fail "No Ready nodes found"
not_ready="$(echo "$nodes_out" | awk '$2 != "Ready" {print $1}')"
[[ -z "$not_ready" ]] || fail "Nodes not Ready: $not_ready"
ok "All listed nodes are Ready"

bootstrap_counts() {
  job_status bootstrap
}

bootstrap_succeeded() {
  local succeeded failed active
  read -r succeeded failed active <<<"$(bootstrap_counts)"
  [[ "${succeeded:-0}" -ge 1 ]]
}

bootstrap_failed() {
  local succeeded failed active
  read -r succeeded failed active <<<"$(bootstrap_counts)"
  [[ "${failed:-0}" -ge 1 && "${succeeded:-0}" -eq 0 ]]
}

bootstrap_line="$(bootstrap_counts)"
log "bootstrap job status succeeded/failed/active: $bootstrap_line"
if [[ "$bootstrap_line" == missing* ]]; then
  fail "bootstrap Job is missing"
fi
if bootstrap_failed; then
  dump_bootstrap_diagnostics
  fail "bootstrap Job failed"
fi
if ! bootstrap_succeeded; then
  check "bootstrap Job completed (timeout 7200s)"
  elapsed=0
  while (( elapsed < 7200 )); do
    if bootstrap_failed; then
      dump_bootstrap_diagnostics
      fail "bootstrap Job failed"
    fi
    if bootstrap_succeeded; then
      break
    fi
    sleep 20
    elapsed=$((elapsed + 20))
    log "  waiting ${elapsed}/7200s: bootstrap Job completed"
  done
  if ! bootstrap_succeeded; then
    dump_bootstrap_diagnostics
    fail "bootstrap Job did not complete: $(bootstrap_counts)"
  fi
fi
ok "bootstrap Job completed"

wait_until 600 10 "/ready returns 200 and model_loaded=true" ready_is_ok
pass_step
