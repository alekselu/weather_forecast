#!/usr/bin/env bash
# Exercise the exact shell entrypoints used by Jenkins without cloud credentials or VMs.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
test_dir="$(mktemp -d)"
trap 'rm -rf -- "$test_dir"' EXIT
project="$test_dir/project"
mkdir -p "$project/infra/terraform" "$project/infra/ansible" "$project/.deploy/images" "$test_dir/bin"
cp "$root/deploy.sh" "$project/"

export TRACE="$test_dir/commands"
export REAL_PYTHON="$(command -v python3)"
export WEATHER_TOOLS_HOME="$test_dir/tools"
export WEATHER_TF_STATE_DIR="$test_dir/state"
export PATH="$test_dir/bin:$PATH"
export NAME_PREFIX=weather-jenkins WORKERS=1
export OS_AUTH_URL=https://keystone.example/v3
export SSH_KEY_PATH="$test_dir/test-key"
touch "$SSH_KEY_PATH" "$SSH_KEY_PATH.pub"

cat > "$test_dir/bin/terraform" <<'SH'
#!/usr/bin/env bash
printf 'terraform %s\n' "$*" >> "$TRACE"
if [[ "$2" == output ]]; then
  case "${5:-}" in
    ansible_inventory) printf '[control]\nweather-jenkins-cp ansible_host=192.0.2.10\n' ;;
    control_internal_ip) printf '192.0.2.10' ;;
    control_floating_ip) ;;
  esac
fi
SH

cat > "$test_dir/bin/ansible-playbook" <<'SH'
#!/usr/bin/env bash
printf 'ansible-playbook %s\n' "$*" >> "$TRACE"
if [[ "${FAIL_VERIFY:-0}" == 1 && "$*" == *verify.yml* ]]; then exit 42; fi
SH

cat > "$test_dir/bin/python3" <<'SH'
#!/usr/bin/env bash
if [[ "$1" == '-' && "$#" == 3 ]]; then
  cat >/dev/null
  printf 'mock quotas\n'
else
  exec "$REAL_PYTHON" "$@"
fi
SH

cat > "$test_dir/bin/curl" <<'SH'
#!/usr/bin/env bash
exit 0
SH

cat > "$test_dir/bin/docker" <<'SH'
#!/usr/bin/env bash
if [[ "${MOCK_DOCKER_READY:-0}" == 1 && "$1" == version ]]; then
  printf '27.2.0\n'
  exit 0
fi
exit 1
SH

chmod +x "$test_dir/bin/"*
printf '#!/usr/bin/env bash\nexit 0\n' > "$project/.deploy/k0s"
chmod +x "$project/.deploy/k0s"
printf 'bundle' > "$project/.deploy/k0s-images.tar"
for archive in weather-forecast-api.tar weather-forecast-frontend.tar postgres-15.tar minio.tar local-path-provisioner.tar busybox.tar; do
  printf 'archive' > "$project/.deploy/images/$archive"
done

for phase in preflight artifacts infrastructure cluster application verify endpoints; do
  bash "$project/deploy.sh" stage "$phase"
done

plan_trace="$test_dir/plan-commands"
TRACE="$plan_trace" NAME_PREFIX=weather-defense-demo bash "$project/deploy.sh" stage plan
grep -Fq "plan -state=$WEATHER_TF_STATE_DIR/weather-defense-demo.tfstate" "$plan_trace"
if grep -Eq 'terraform .* (apply|destroy) ' "$plan_trace"; then
  printf 'The plan stage changes infrastructure\n' >&2
  exit 1
fi

grep -Fq "apply -state=$WEATHER_TF_STATE_DIR/weather-jenkins.tfstate" "$TRACE"
grep -Fq "site.yml --private-key $SSH_KEY_PATH" "$TRACE"
grep -Fq -- '--tags cluster' "$TRACE"
grep -Fq -- '--tags application' "$TRACE"
grep -Fq 'verify.yml' "$TRACE"
[[ -s "$project/infra/ansible/inventory.weather-jenkins.ini" ]]
mv "$project/.deploy/images/minio.tar" "$test_dir/minio.tar"
if bash "$project/deploy.sh" stage preflight; then
  printf 'Preflight accepted missing images while Docker is unavailable\n' >&2
  exit 1
fi
MOCK_DOCKER_READY=1 bash "$project/deploy.sh" stage preflight
if MOCK_DOCKER_READY=1 USE_PREBUILT_IMAGES=true bash "$project/deploy.sh" stage preflight; then
  printf 'Explicit prebuilt mode accepted incomplete archives\n' >&2
  exit 1
fi
mv "$test_dir/minio.tar" "$project/.deploy/images/minio.tar"
MOCK_DOCKER_READY=1 USE_PREBUILT_IMAGES=true bash "$project/deploy.sh" stage artifacts
mkdir -p "$test_dir/prebuilt/images"
mv "$project/.deploy/images/weather-forecast-api.tar" "$test_dir/prebuilt/images/"
USE_PREBUILT_IMAGES=true WEATHER_PREBUILT_DIR="$test_dir/prebuilt" bash "$project/deploy.sh" stage preflight
[[ -L "$project/.deploy/images/weather-forecast-api.tar" ]]
if FAIL_VERIFY=1 bash "$project/deploy.sh" stage verify; then
  printf 'Verification failure was ignored\n' >&2
  exit 1
else
  [[ "$?" == 42 ]]
fi

cat > "$WEATHER_TF_STATE_DIR/weather-jenkins.tfstate" <<'JSON'
{"outputs":{"control_name":{"value":"weather-jenkins-cp"},"worker_internal_ips":{"value":["192.0.2.11","192.0.2.12"]}}}
JSON
if bash "$project/deploy.sh" stage infrastructure; then
  printf 'An unsafe worker-count reduction was allowed\n' >&2
  exit 1
fi

# The live weather-forecast CLI keeps the repository state even if Jenkins state dir is set.
: > "$TRACE"
NAME_PREFIX=weather-forecast bash "$project/deploy.sh" deploy
grep -Fq "apply -state=$project/infra/terraform/terraform.tfstate" "$TRACE"
if grep -Fq "apply -state=$WEATHER_TF_STATE_DIR/weather-forecast.tfstate" "$TRACE"; then
  printf 'Live weather-forecast deploy used the Jenkins state directory\n' >&2
  exit 1
fi

# The established command still uses the original state path and untagged playbook.
: > "$TRACE"
unset WEATHER_TF_STATE_DIR
NAME_PREFIX=weather-forecast bash "$project/deploy.sh" deploy
grep -Fq "apply -state=$project/infra/terraform/terraform.tfstate" "$TRACE"
grep -Fq 'site.yml' "$TRACE"
if grep -Fq -- '--tags' "$TRACE"; then
  printf 'The original deploy unexpectedly used filtered Ansible tasks\n' >&2
  exit 1
fi
printf 'Jenkins deployment stage tests PASSED\n'
