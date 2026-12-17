# prune_mirror_registry

Deletes superseded content from the bastion's mirror registry, which otherwise only
ever grows: every `mirror-refresh.yaml` adds content and nothing removes the old.

## tl;dr

### To use this correctly:
- Run `bastion/playbooks/prune-mirror-registry.yaml` **after** an upgrade has completed.
- Name what to delete: `prune_mirror_registry_openshift_versions: ["4.22.17"]`
  (the old release), and/or `prune_mirror_registry_operators` /
  `prune_mirror_registry_additional_images` for operator/image content.
- The first run is a dry run: it generates and prints the delete list. Review it, then
  re-run with `-e prune_mirror_registry_confirm=true`.
- Never name the running or target release — the role refuses (checks `ClusterVersion`
  and `openshift_version`).

## Full Details

Wraps oc-mirror v2's delete workflow (tech preview upstream): render a
`DeleteImageSetConfiguration`, `oc-mirror delete --generate` to list the images, then
`oc-mirror delete --delete-yaml-file` to remove them. It replaces
`sno_upgrade`'s `oc adm prune images`, which can't touch this registry.

- **Manifests only.** oc-mirror deletes manifests from the registry, not blobs. Space
  comes back when Quay garbage-collects the unreferenced blobs, on Quay's own
  schedule and tag-expiration (time machine) window — not immediately. **Unverified
  against a real mirror-registry yet**: after a first run, check free space in
  `{{ mirror_registry_install_dir }}`/podman storage over the following days, and tune
  Quay's `DEFAULT_TAG_EXPIRATION` if reclaim is too slow.
- **Operators:** pin specific packages. Listing only a catalog deletes the catalog
  image, and every operator in it, from the mirror.
- **`prune_mirror_registry_force_cache_delete`** (default `false`) also clears the
  local oc-mirror cache (`oc_mirror_cache_dir`). oc-mirror makes no check for blobs
  shared with other images there, so read the delete list first.
- **Recovery:** the bundle's archives (`mirror_archive_dir`) can re-push content with a
  `mirror-refresh.yaml` run. Keep the bundle until you're sure.
- Old release image *digests* the node already pulled are not affected; the node's
  own image store is reclaimed by kubelet GC.
