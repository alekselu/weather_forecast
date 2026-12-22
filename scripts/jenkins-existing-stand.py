"""Back up and compare the live application's persistent state across an in-place update."""

import argparse
import ipaddress
import json
import os
import re
import shlex
import subprocess
from pathlib import Path


def remote(host, *command):
    result = subprocess.run(
        [
            "ssh",
            "-i",
            os.environ["SSH_KEY_PATH"],
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            "ConnectTimeout=15",
            f"ubuntu@{host}",
            shlex.join(command),
        ],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
    )
    return result.stdout.strip()


def collect(control, worker):
    def kubectl(*args):
        return remote(control, "sudo", "k0s", "kubectl", *args)

    nodes = json.loads(kubectl("get", "nodes", "-o", "json"))["items"]
    expected = {"weather-forecast-cp": control, "weather-forecast-worker-1": worker}
    actual = {
        n["metadata"]["name"]: next(
            a["address"] for a in n["status"]["addresses"] if a["type"] == "InternalIP"
        )
        for n in nodes
    }
    if actual != expected:
        raise RuntimeError(f"Unexpected cluster identity: {actual}")
    for node in nodes:
        if not any(
            c["type"] == "Ready" and c["status"] == "True"
            for c in node["status"]["conditions"]
        ):
            raise RuntimeError(f"Node is not Ready: {node['metadata']['name']}")

    pvcs = json.loads(kubectl("-n", "weather-forecast", "get", "pvc", "-o", "json"))[
        "items"
    ]
    volumes = {}
    for pvc in pvcs:
        name = pvc["metadata"]["name"]
        if (
            name in ("postgres-data", "minio-data")
            and pvc["status"]["phase"] == "Bound"
        ):
            volumes[name] = {
                "uid": pvc["metadata"]["uid"],
                "volume": pvc["spec"]["volumeName"],
            }
    if set(volumes) != {"postgres-data", "minio-data"}:
        raise RuntimeError("Both original data PVCs must be Bound")

    sql = """SELECT json_build_object(
        'cities',(SELECT count(*) FROM city),
        'daily',(SELECT count(*) FROM weather_daily),
        'hourly',(SELECT count(*) FROM weather_hourly),
        'versions',(SELECT count(*) FROM model_versions),
        'active_model',(SELECT version_id FROM model_versions WHERE is_active),
        'active_runs',(SELECT count(*) FROM training_runs WHERE status IN ('pending','running','aggregating'))
    )::text;"""
    database = json.loads(
        kubectl(
            "-n",
            "weather-forecast",
            "exec",
            "postgres-0",
            "--",
            "psql",
            "-U",
            "weather",
            "-d",
            "weather",
            "-tAc",
            sql,
        )
    )
    if not database["active_model"] or database["active_runs"]:
        raise RuntimeError(
            "An active model and an idle training queue are required for an in-place update"
        )
    pods = json.loads(
        kubectl(
            "-n",
            "weather-forecast",
            "get",
            "pods",
            "-l",
            "app in (api,frontend)",
            "-o",
            "json",
        )
    )["items"]
    secret_uid = kubectl(
        "-n",
        "weather-forecast",
        "get",
        "secret",
        "weather-secret",
        "-o",
        "jsonpath={.metadata.uid}",
    )
    snapshot = {
        "nodes": {n["metadata"]["name"]: n["metadata"]["uid"] for n in nodes},
        "volumes": volumes,
        "secret_uid": secret_uid,
        "database": database,
        "application_pods": sorted(
            p["metadata"]["uid"]
            for p in pods
            if not p["metadata"].get("deletionTimestamp")
        ),
    }
    return snapshot


def backup(control, worker, snapshot, tag):
    if not re.fullmatch(r"[A-Za-z0-9._-]+", tag):
        raise ValueError("Invalid backup tag")
    directory = f"/var/backups/weather-forecast/{tag}"
    for host in (control, worker):
        remote(host, "sudo", "install", "-d", "-m", "0700", directory)

    dump = shlex.quote(f"{directory}/postgres.dump")
    remote(
        control,
        "sudo",
        "sh",
        "-c",
        f"set -eu; umask 077; k0s kubectl -n weather-forecast exec postgres-0 -- pg_dump -U weather -d weather -Fc > {dump}; k0s kubectl -n weather-forecast exec -i postgres-0 -- pg_restore -l < {dump} >/dev/null",
    )

    pv = json.loads(
        remote(
            control,
            "sudo",
            "k0s",
            "kubectl",
            "get",
            "pv",
            snapshot["volumes"]["minio-data"]["volume"],
            "-o",
            "json",
        )
    )
    path = (pv["spec"].get("hostPath") or pv["spec"].get("local") or {}).get("path", "")
    nodes = pv["spec"]["nodeAffinity"]["required"]["nodeSelectorTerms"][0][
        "matchExpressions"
    ][0]["values"]
    if not path.startswith("/opt/local-path-provisioner/") or nodes != [
        "weather-forecast-worker-1"
    ]:
        raise RuntimeError("Unexpected MinIO volume location; backup aborted")
    archive = f"{directory}/minio.tar.gz"
    remote(
        worker,
        "sudo",
        "sh",
        "-c",
        f"set -eu; umask 077; tar -czf {shlex.quote(archive)} -C {shlex.quote(path)} .; tar -tzf {shlex.quote(archive)} >/dev/null",
    )
    print(
        f"Verified PostgreSQL dump and MinIO archive on the original nodes: {directory}"
    )


def compare(before, after):
    for key in ("nodes", "volumes", "secret_uid"):
        if before[key] != after[key]:
            raise RuntimeError(f"Original {key} changed")
    previous, current = before["database"], after["database"]
    if previous["active_model"] != current["active_model"]:
        raise RuntimeError("Active model changed during update")
    for key in ("cities", "daily", "hourly", "versions"):
        if current[key] < previous[key]:
            raise RuntimeError(f"Database count decreased: {key}")
    if set(before["application_pods"]) & set(after["application_pods"]):
        raise RuntimeError("Old application pods still present after rolling restart")
    print(
        "Original nodes, PVCs, secret, model and database counts preserved; application pods replaced."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("before", "after"))
    parser.add_argument("--directory", required=True, type=Path)
    args = parser.parse_args()
    control = str(ipaddress.IPv4Address(os.environ["CONTROL_IP"]))
    worker = str(ipaddress.IPv4Address(os.environ["WORKER_IP"]))
    snapshot = collect(control, worker)
    args.directory.mkdir(parents=True, exist_ok=True)
    destination = args.directory / f"{args.phase}.json"
    destination.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(snapshot, indent=2))
    if args.phase == "before":
        backup(control, worker, snapshot, os.environ["BUILD_TAG"])
    else:
        compare(
            json.loads((args.directory / "before.json").read_text(encoding="utf-8")),
            snapshot,
        )


if __name__ == "__main__":
    main()
