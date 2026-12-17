"""Shared helpers for scan_archive_gaps.py and build_cache_handoff.py."""
import json
import os
import re
import tarfile

_BLOB_RE = re.compile(r"blobs/sha256/[0-9a-f]{2}/([0-9a-f]{64})/data$")


def archive_digests(archive_dir):
    """Blob digests present in the mirror_*.tar files in archive_dir."""
    digests = set()
    if os.path.isdir(archive_dir):
        for name in sorted(os.listdir(archive_dir)):
            if name.endswith(".tar"):
                with tarfile.open(os.path.join(archive_dir, name)) as tf:
                    for member in tf.getnames():
                        m = _BLOB_RE.search(member)
                        if m:
                            digests.add(m.group(1))
    return digests


def previous_digests(path):
    """Blob digests archived by earlier bundles: an oc-mirror .history file
    ("sha256:<hex>" per line), or an empty/missing file for none."""
    if not path or not os.path.isfile(path):
        return set()
    with open(path) as f:
        return {line.strip().split(":")[-1] for line in f if line.strip()}


def referenced_digests(registry_v2_dir, repo_dir):
    """Manifest, config and layer digests a cache repo's revisions reference."""
    digests = set()
    revisions_dir = os.path.join(repo_dir, "_manifests/revisions/sha256")
    if not os.path.isdir(revisions_dir):
        return digests
    for rev in os.listdir(revisions_dir):
        digests.add(rev)
        blob_path = os.path.join(registry_v2_dir, "blobs/sha256", rev[:2], rev, "data")
        if not os.path.exists(blob_path):
            continue
        with open(blob_path) as f:
            try:
                manifest = json.load(f)
            except ValueError:
                continue
        if "config" in manifest:
            digests.add(manifest["config"]["digest"].split(":")[1])
        for layer in manifest.get("layers", []):
            digests.add(layer["digest"].split(":")[1])
        for sub in manifest.get("manifests", []):
            digests.add(sub["digest"].split(":")[1])
    return digests
