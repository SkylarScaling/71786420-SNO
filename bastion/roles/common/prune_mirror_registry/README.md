# prune_mirror_registry

Deletes superseded content from the bastion's mirror registry, which otherwise only
ever grows: every `mirror-refresh.yaml` adds content and nothing removes the old.

## tl;dr

### To use this correctly:
- Run `prune-mirror-registry.yaml` **from the extracted bundle's `bastion/playbooks`**
  (the same place as `mirror-refresh.yaml`), **after** an upgrade has completed. A
  separate checkout doesn't have the bundle's paths, and the delete then can't find
  what disk-to-mirror left behind.
- Name what to delete:
  - `prune_mirror_registry_openshift_versions: ["4.22.17"]` for an old release;
  - `prune_mirror_registry_operators` and/or `prune_mirror_registry_additional_images`
    for operator or image content.
- Only use operator catalogs this bastion pushed, at the tag that was mirrored. The
  catalogs pushed are listed by `ls <mirror_archive_dir>/working-dir/operator-catalogs/`.
- The first run is a dry run: it generates and prints the delete list, with an estimate
  of the space it would free. Review it, then re-run with
  `-e prune_mirror_registry_confirm=true`.
- Never name the running or target release. The role refuses, after checking
  `ClusterVersion` and `openshift_version`.
- Space comes back after Quay's time machine window (`mirror_registry_tag_expiration`,
  default `3d`), not right away.

## Full Details

Wraps oc-mirror v2's delete workflow (tech preview upstream). It renders a
`DeleteImageSetConfiguration`, runs `oc-mirror delete --generate` to list the images,
then `oc-mirror delete --delete-yaml-file` to remove them. It replaces
`sno_upgrade`'s `oc adm prune images`, which can't touch this registry.

### Requirements: same workspace and cache as disk-to-mirror

Verified with oc-mirror 4.22.17 on 2026-12-18, against a local registry with all
internet access blocked. Generate and delete both work fully offline, as long as they
use the workspace (`mirror_archive_dir`) and cache (`oc_mirror_cache_dir`) that
`deploy_mirror_registry`'s disk-to-mirror push used. To work out which images belong
to an operator package, oc-mirror reads the catalog from:
- `<mirror_archive_dir>/working-dir/operator-catalogs/<catalog-name>/`, which
  disk-to-mirror writes when it unpacks the archive;
- the catalog image in the cache, looked up by tag.

| Missing | What oc-mirror does |
|---|---|
| The catalog's directory under `working-dir/operator-catalogs/` | Falls back to the source registry (`registry.redhat.io`), which times out on a disconnected bastion |
| The catalog tag in the cache, e.g. `v4.20` when only `v4.22` was mirrored, or the wrong cache directory | Fails with `manifest unknown` |

Before running oc-mirror, the role checks:
- `working-dir` exists;
- the cache holds pushed content (its `.pushed-bundles` record, or blobs on older
  bastions);
- every operator catalog named has a directory under `working-dir/operator-catalogs/`.

It also warns if the playbook isn't running from the extracted bundle, where paths
come from the bundle's resolved vars. If generating the list still fails, the message
says which of the two cases above it was.

### Operator and image entries are passed through

`prune_mirror_registry_operators` and `prune_mirror_registry_additional_images` are
written into the `DeleteImageSetConfiguration` as given, so any field it supports
works:
- **Operators:** `catalog`, `full`, `packages[].name`, `packages[].minVersion`/
  `maxVersion`, and `packages[].channels[]` with its own `name`/`minVersion`/
  `maxVersion`.
- **Additional images:** a plain image reference, or a dict with `name`,
  `targetRepo`, `targetTag`.

Example: deleting an old operator version after an upgrade.

```yaml
prune_mirror_registry_operators:
  - catalog: registry.redhat.io/redhat/redhat-operator-index:v4.22
    packages:
      - name: rhods-operator
        channels:
          - name: stable-3.4
            minVersion: '3.4.0'
            maxVersion: '3.4.2'
```

- **Pin versions.** The docs don't say what a bare package name selects for deletion,
  so give `minVersion`/`maxVersion` and check the dry-run list.
- **Quote versions.** YAML reads an unquoted `5.10` as the number `5.1`.
- **No field checking.** A misspelled field is passed to oc-mirror unchanged and may
  be silently ignored, which could make the delete broader than intended. The dry-run
  list is the check.

The platform section keeps the `prune_mirror_registry_openshift_versions` shortcut:
one exact z-stream per entry, plus the in-use-release check above.

### What gets deleted, and when space comes back

- **Manifests only.** oc-mirror deletes manifests from the registry, not blobs. In
  the 2026-12-18 test, registry storage was unchanged right after a successful delete.
- **Time machine.** Quay keeps deleted tags in its time machine, then garbage-collects
  the blobs no other image uses. That's `deploy_mirror_registry`'s
  `mirror_registry_tag_expiration`, default `3d` (Quay's own default is 2 weeks). See
  that role's README, "Time machine".
- **Shared layers stay.** Layers shared with remaining images are never freed.
  Consecutive releases and operator versions share most layers, so expect a fraction
  of the deleted content's nominal size.
- **Signatures stay.** oc-mirror leaves the deleted images' signature tags (`*.sig`)
  behind. They're small, but they keep the repositories listed.
- **Catalog images stay.** The catalog image itself isn't deleted when packages from
  it are, as oc-mirror's docs state, since other operators may still need it.
- **`prune_mirror_registry_force_cache_delete`** (default `false`) also clears the
  matching content from the local oc-mirror cache (`oc_mirror_cache_dir`). oc-mirror
  makes no check for blobs shared with other images there, so read the delete list
  first. Leave it off unless you need the space: the cache is what a re-push recovers
  from.

### Estimated space

Every run prints about how much space the delete frees once the time machine window
passes, worked out by `files/estimate_prune_space.py` from the bastion's oc-mirror
cache. The cache holds everything pushed from this bastion, so it stands in for the
registry's contents. The estimate:
- takes each image on the delete list, plus the platform images of a multi-arch index;
- counts the blobs those images use that no remaining image in the cache uses, and
  adds up their size;
- reports how many blobs are shared with remaining images, and so stay;
- lists images it couldn't find in the cache, which aren't counted.

The figure is approximate. Content that reached Quay some other way (e.g.
`push-app-images.yaml`) isn't in the cache, so a blob that content shares could be
counted as freed. Quay garbage collection also runs in the background, so space can
take a while longer than the window to come back. If the estimate can't run (e.g. no
cache), the report says so and the prune still works.

### Recovery

Content deleted by mistake stays recoverable in Quay's time machine until the window
passes. After that, re-push it with `mirror-refresh.yaml` from the bastion's oc-mirror
cache. If the cache was cleared, re-stage on staging with
`oc_mirror_force_restart=true` for a full bundle. The archive tars in
`mirror_archive_dir` only hold the latest, possibly incremental, bundle.

Old release image *digests* the node already pulled are not affected; the node's own
image store is reclaimed by kubelet GC.
