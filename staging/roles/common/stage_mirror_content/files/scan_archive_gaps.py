#!/usr/bin/env python3
"""Find any oc-mirror cache repo whose referenced blobs are in neither this
bundle's mirror_*.tar archive(s) nor an earlier bundle — see the "Known
oc-mirror --v2 defect: multi-catalog mirror-to-disk can drop a tag's blob"
section of this role's README.

Usage: scan_archive_gaps.py <registry_v2_dir> <archive_dir> [<previous_history_file>]
<previous_history_file> lists blobs archived by earlier bundles (already on the
bastion); each new bundle only carries content oc-mirror hasn't archived before.
Prints {"gap_repos": [...], "repos_checked": N, "archive_blobs": N,
"previous_blobs": N} to stdout.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mirror_digests import archive_digests, previous_digests, referenced_digests

registry_v2_dir, archive_dir = sys.argv[1:3]
previous_file = sys.argv[3] if len(sys.argv) > 3 else None
repos_root = os.path.join(registry_v2_dir, "repositories")

repo_dirs = []
if os.path.isdir(repos_root):
    for root, _dirs, _files in os.walk(repos_root):
        if os.path.basename(root) == "_manifests":
            repo_dirs.append(os.path.dirname(root))

in_archive = archive_digests(archive_dir)
previous = previous_digests(previous_file)
available = in_archive | previous

gap_repos = sorted(
    os.path.relpath(repo_dir, repos_root)
    for repo_dir in repo_dirs
    if referenced_digests(registry_v2_dir, repo_dir) - available
)

print(json.dumps({
    "gap_repos": gap_repos,
    "repos_checked": len(repo_dirs),
    "archive_blobs": len(in_archive),
    "previous_blobs": len(previous),
}))
