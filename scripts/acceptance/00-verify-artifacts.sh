#!/usr/bin/env bash
# Verify that images already placed on VMs are present, complete and intact.
# Does not copy files and does not recreate VMs.
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
acceptance_init "00-verify-artifacts"

require_cmd ssh
require_cmd sha256sum
require_cmd tar
require_ssh_key

check "Local artifacts exist"
[[ -f "$ROOT/.deploy/k0s-images.tar" ]] || fail "Missing local .deploy/k0s-images.tar"
[[ -f "$ROOT/.deploy/k0s" ]] || fail "Missing local .deploy/k0s"
compgen -G "$ROOT/.deploy/images/*.tar" >/dev/null || fail "Missing local .deploy/images/*.tar"
ok "Local artifacts exist"

for ip in "$CONTROL_IP" $WORKER_IPS; do
  log "===== verify artifacts on $ip ====="
  verify_node_artifacts "$ip"
done

pass_step
