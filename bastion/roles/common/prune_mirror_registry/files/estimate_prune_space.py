"""Estimate the space a prune frees once Quay garbage-collects it.

Usage: estimate_prune_space.py <delete-images.yaml> <cache registry/v2 dir>

Counts the blobs used by the images on the delete list that no other image in the
oc-mirror cache still uses. The cache holds everything pushed from this bastion, so
it stands in for the registry's contents. Prints one JSON object.
"""
import json
import os
import re
import sys

import yaml

_REF_RE = re.compile(r"^(?:docker://)?[^/]+/(?P<repo>[^@]+?)(?:@sha256:(?P<d1>[0-9a-f]{64})|:sha256-(?P<d2>[0-9a-f]{64})|:(?P<tag>[^:/@]+))?$")


def blob_path(v2, digest):
    return os.path.join(v2, "blobs/sha256", digest[:2], digest, "data")


def read_manifest(v2, digest, cache):
    if digest not in cache:
        manifest = None
        try:
            with open(blob_path(v2, digest)) as f:
                manifest = json.load(f)
        except (OSError, ValueError):
            pass
        cache[digest] = manifest if isinstance(manifest, dict) else None
    return cache[digest]


def blobs_of(v2, digest, manifests):
    """The manifest itself plus its config and layers (children of an index are
    listed separately, since each is its own revision in the repo)."""
    out = {digest}
    m = read_manifest(v2, digest, manifests)
    if m:
        if "config" in m:
            out.add(m["config"]["digest"].split(":")[-1])
        out.update(layer["digest"].split(":")[-1] for layer in m.get("layers", []))
    return out


def children_of(v2, digest, manifests):
    m = read_manifest(v2, digest, manifests)
    return [c["digest"].split(":")[-1] for c in (m or {}).get("manifests", [])]


def main(delete_yaml, v2):
    with open(delete_yaml) as f:
        doc = yaml.safe_load(f) or {}
    items = doc.get("items") or doc.get("delete") or []

    repos_dir = os.path.join(v2, "repositories")
    if not os.path.isdir(repos_dir):
        sys.exit("no oc-mirror cache repositories under " + v2)
    revisions = {}  # repo -> set of manifest digests
    for root, dirs, _ in os.walk(repos_dir):
        if os.path.basename(root) == "_manifests":
            repo = os.path.relpath(os.path.dirname(root), repos_dir)
            rev_dir = os.path.join(root, "revisions/sha256")
            revisions[repo] = set(os.listdir(rev_dir)) if os.path.isdir(rev_dir) else set()
            dirs[:] = []
        else:
            dirs[:] = [d for d in dirs if d == "_manifests" or not d.startswith("_")]

    manifests = {}
    deleted = set()  # (repo, digest)
    related = set()
    unmatched = []
    for item in items:
        ref = item.get("imageReference", "")
        related.update(b.split(":")[-1] for b in item.get("relatedBlobs") or [])
        m = _REF_RE.match(ref)
        if not m:
            unmatched.append(ref)
            continue
        repo, digest = m.group("repo"), m.group("d1") or m.group("d2")
        if not digest and m.group("tag"):
            try:
                with open(os.path.join(repos_dir, repo, "_manifests/tags", m.group("tag"), "current/link")) as f:
                    digest = f.read().strip().split(":")[-1]
            except OSError:
                pass
        matches = [repo] if digest in revisions.get(repo, ()) else [r for r, revs in revisions.items() if digest in revs]
        if not digest or not matches:
            unmatched.append(ref)
            continue
        for r in matches:
            todo = [digest]
            while todo:
                d = todo.pop()
                if (r, d) not in deleted:
                    deleted.add((r, d))
                    todo.extend(children_of(v2, d, manifests))

    deleted_blobs = set(related)
    for _, d in deleted:
        deleted_blobs |= blobs_of(v2, d, manifests)

    kept_blobs = set()
    for repo, revs in revisions.items():
        for d in revs:
            if (repo, d) not in deleted:
                kept_blobs |= blobs_of(v2, d, manifests)

    freed = 0
    freed_count = 0
    for d in deleted_blobs - kept_blobs:
        try:
            freed += os.stat(blob_path(v2, d)).st_size
            freed_count += 1
        except OSError:
            pass

    print(json.dumps({
        "images": len(items),
        "unmatched": unmatched,
        "blobs": len(deleted_blobs),
        "shared_blobs": len(deleted_blobs & kept_blobs),
        "freed_blobs": freed_count,
        "freed_bytes": freed,
        "freed_gb": round(freed / 2**30, 1),
    }))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
