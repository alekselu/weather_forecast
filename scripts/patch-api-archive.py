"""Append the current adaptive-training source files to a cached OCI API image."""

import argparse
import gzip
import hashlib
import io
import json
import os
import tarfile
from pathlib import Path


def encoded(value):
    return json.dumps(value, separators=(",", ":")).encode()


def digest(value):
    return "sha256:" + hashlib.sha256(value).hexdigest()


def blob_path(value):
    return "blobs/sha256/" + value.removeprefix("sha256:")


def add_bytes(archive, name, data):
    member = tarfile.TarInfo(name)
    member.size = len(data)
    member.mode = 0o644
    archive.addfile(member, io.BytesIO(data))


def descriptor(data, media_type):
    return {"mediaType": media_type, "digest": digest(data), "size": len(data)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    args = parser.parse_args()
    if args.archive.resolve() == args.output.resolve():
        raise ValueError("Output must be a new archive")
    layer_data = io.BytesIO()
    with tarfile.open(fileobj=layer_data, mode="w") as layer:
        for name in (
            "app/config.py",
            "app/ml/training/coordinator.py",
            "app/ml/training/training_registry.py",
        ):
            add_bytes(layer, "app/" + name, (args.root / name).read_bytes())
    raw_layer = layer_data.getvalue()
    compressed_layer = gzip.compress(raw_layer, mtime=0)
    layer_desc = descriptor(
        compressed_layer, "application/vnd.oci.image.layer.v1.tar+gzip"
    )

    with tarfile.open(args.archive) as source:

        def read(name):
            return json.load(source.extractfile(name))

        index = read("index.json")
        docker_manifest = read("manifest.json")
        assert len(docker_manifest) == 1
        entry = docker_manifest[0]
        assert "weather-forecast-api:local" in entry["RepoTags"]
        root_descriptor = index["manifests"][0]
        nested = read(blob_path(root_descriptor["digest"]))
        manifest_descriptor = next(
            d
            for d in nested["manifests"]
            if d.get("platform", {}).get("architecture") == "amd64"
            and d.get("platform", {}).get("os") == "linux"
        )
        manifest = read(blob_path(manifest_descriptor["digest"]))
        assert blob_path(manifest["config"]["digest"]) == entry["Config"]
        config = read(entry["Config"])
        config["rootfs"]["diff_ids"].append(digest(raw_layer))
        config.setdefault("history", []).append(
            {"created_by": "COPY adaptive training source files /app/app/"}
        )
        config_data = encoded(config)
        config_desc = descriptor(config_data, manifest["config"]["mediaType"])
        manifest["config"] = config_desc
        manifest["layers"].append(layer_desc)
        manifest_data = encoded(manifest)
        new_manifest = descriptor(manifest_data, manifest_descriptor["mediaType"])
        new_manifest["platform"] = manifest_descriptor["platform"]
        new_manifest["annotations"] = root_descriptor.get("annotations", {})
        index["manifests"] = [new_manifest]
        entry["Config"] = blob_path(config_desc["digest"])
        entry["Layers"].append(blob_path(layer_desc["digest"]))
        additions = {
            blob_path(layer_desc["digest"]): compressed_layer,
            blob_path(config_desc["digest"]): config_data,
            blob_path(new_manifest["digest"]): manifest_data,
            "index.json": encoded(index),
            "manifest.json": encoded(docker_manifest),
        }
        with tarfile.open(args.output, "w") as output:
            for member in source:
                if member.name not in additions:
                    output.addfile(
                        member, source.extractfile(member) if member.isfile() else None
                    )
            for name, data in additions.items():
                add_bytes(output, name, data)
    with tarfile.open(args.output) as result:
        for name, data in additions.items():
            assert result.extractfile(name).read() == data
    print(f"Updated image manifest: {new_manifest['digest']}")
    print(f"Archive size: {os.path.getsize(args.output)} bytes")


if __name__ == "__main__":
    main()
