#!/usr/bin/env bash
set -euo pipefail

TOOLS_HOME="${WEATHER_TOOLS_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/weather-forecast-tools}"
mkdir -p "$TOOLS_HOME/bin"
export PATH="$TOOLS_HOME/bin:$PATH"

for tool in curl python3 sha256sum; do
  command -v "$tool" >/dev/null || { echo "Missing prerequisite: $tool" >&2; exit 1; }
done

if ! command -v terraform >/dev/null; then
  version=1.10.5
  case "$(uname -m)" in
    x86_64) arch=amd64 ;;
    aarch64|arm64) arch=arm64 ;;
    *) echo "Unsupported Terraform architecture" >&2; exit 1 ;;
  esac
  archive="terraform_${version}_linux_${arch}.zip"
  temp="$(mktemp -d)"
  base="https://releases.hashicorp.com/terraform/$version"
  curl -fsSL --retry 2 -o "$temp/$archive" "$base/$archive"
  curl -fsSL --retry 2 -o "$temp/SHA256SUMS" "$base/terraform_${version}_SHA256SUMS"
  (
    cd "$temp"
    awk -v file="$archive" '$2 == file { print }' SHA256SUMS | sha256sum -c -
  )
  python3 - "$temp/$archive" "$TOOLS_HOME/bin/terraform" <<'PY'
import os, sys, zipfile
from pathlib import Path
with zipfile.ZipFile(sys.argv[1]) as archive:
    destination = Path(sys.argv[2])
    temporary = destination.with_suffix(".tmp")
    temporary.write_bytes(archive.read("terraform"))
    temporary.chmod(0o755)
    os.replace(temporary, destination)
PY
  rm -- "$temp/$archive" "$temp/SHA256SUMS"
  rmdir "$temp"
fi

if ! command -v ansible-playbook >/dev/null; then
  python3 -m venv "$TOOLS_HOME/ansible"
  "$TOOLS_HOME/ansible/bin/python" -m pip --disable-pip-version-check install 'ansible-core==2.19.4'
  for tool in ansible ansible-playbook ansible-inventory; do
    ln -sfn "$TOOLS_HOME/ansible/bin/$tool" "$TOOLS_HOME/bin/$tool"
  done
fi
printf 'Deployment tools ready in %s\n' "$TOOLS_HOME/bin"
terraform version | sed -n '1p'
ansible-playbook --version | sed -n '1p'
