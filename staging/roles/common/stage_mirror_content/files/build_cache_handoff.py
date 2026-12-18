#!/usr/bin/env python3
"""Hardlink the minimal oc-mirror cache subset a list of repos need into a
handoff directory laid out exactly like oc-mirror's own --cache-dir, for
package_bastion_bundle/unpack_bastion_bundle to carry to the bastion and merge
into deploy_mirror_registry's --cache-dir before the disk-to-mirror push. See
this role's README ("Known oc-mirror --v2 defect...") for why this exists.

Usage: build_cache_handoff.py [--archive-dir DIR] [--previous FILE]
                              <registry_v2_dir> <handoff_v2_dir> <repo_name> [<repo_name> ...]
Each <repo_name> is a repository path relative to repositories/, e.g.
"openshift/release" or "odf4/odf-rhel9-operator". Blobs already in this bundle's
archive tars (--archive-dir) or archived by an earlier bundle (--previous, an
oc-mirror .history file) are skipped — the bastion already has those.

Prints {"linked": N, "linked_bytes": N, "skipped": N, "unrecoverable":
{"<repo>": ["<digest>", ...], ...}} to stdout — any entry under "unrecoverable" means that repo's manifest references
a blob this cache never had either, so no amount of re-bundling can patch it;
only a fresh oc-mirror run against the real upstream can recover it.
"""
import argparse
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mirror_digests import archive_digests, previous_digests, referenced_digests

parser = argparse.ArgumentParser()
parser.add_argument("--archive-dir")
parser.add_argument("--previous")
parser.add_argument("registry_v2_dir")
parser.add_argument("handoff_v2_dir")
parser.add_argument("repo_names", nargs="+")
args = parser.parse_args()
registry_v2_dir, handoff_v2_dir, repo_names = args.registry_v2_dir, args.handoff_v2_dir, args.repo_names

already_shipped = previous_digests(args.previous)
if args.archive_dir:
    already_shipped |= archive_digests(args.archive_dir)

linked = 0
linked_bytes = 0
skipped = 0
unrecoverable = {}

for repo_name in repo_names:
    repo_src = os.path.join(registry_v2_dir, "repositories", repo_name)
    revisions_dir = os.path.join(repo_src, "_manifests/revisions/sha256")
    if not os.path.isdir(revisions_dir):
        continue

    digests = referenced_digests(registry_v2_dir, repo_src)

    for digest in digests:
        if digest in already_shipped:
            skipped += 1
            continue
        src = os.path.join(registry_v2_dir, "blobs/sha256", digest[:2], digest, "data")
        if not os.path.exists(src):
            unrecoverable.setdefault(repo_name, []).append(digest)
            continue
        dst_dir = os.path.join(handoff_v2_dir, "blobs/sha256", digest[:2], digest)
        os.makedirs(dst_dir, exist_ok=True)
        dst = os.path.join(dst_dir, "data")
        if os.path.exists(dst):
            continue
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
        linked += 1
        linked_bytes += os.path.getsize(dst)

    repo_dst = os.path.join(handoff_v2_dir, "repositories", repo_name)
    if os.path.exists(repo_dst):
        shutil.rmtree(repo_dst)
    shutil.copytree(repo_src, repo_dst)

print(json.dumps({"linked": linked, "linked_bytes": linked_bytes, "skipped": skipped, "unrecoverable": unrecoverable}))
