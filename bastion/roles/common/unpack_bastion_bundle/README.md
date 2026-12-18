# unpack_bastion_bundle

## tl;dr

Bastion-side counterpart of `package_bastion_bundle` — unpacks the staging-produced
bundle and loads its vars into the current run.

### To use this correctly:

- Extract the staging-produced `tar.gz` into `bastion_bundle_dir` (`~/sno-deploy` by
  default) before running `provision-sno.yaml` — this role fails fast with guidance
  if it isn't there.
- Don't delete the `tar.gz`/`.sha256` before this role runs — it verifies the
  checksum automatically if both are present.
- Set `debug_vars: true` (inventory.yaml) to print key resolved vars right after
  they're loaded, to confirm what the bastion actually believes its own config to be
  (a curated subset — secrets are never printed even with this on).

## Full Details:

First task in `bastion/playbooks/provision-sno.yaml` — the bastion-side counterpart
of staging's `package_bastion_bundle`. Lays down what the bundle carried: mirrored
registry content into `mirror_archive_dir`, the installer tarballs/RPMs into
`mirror_installers_dir`, the release-content oc-mirror cache handoff into
`oc_mirror_cache_dir` (see below), `openshift-install`/`oc`/`helm`/`rclone` into
`bin_dir`, the flattened per-environment vars into
`bastion/playbooks/group_vars/all.yaml` (read by every other playbook in this tree
via Ansible's normal `group_vars` auto-load), and the relay key into the path that
same vars file's `ssh_private_key` points at (see below).

`helm` isn't used by anything in this repo's own automation — it's extracted here
purely so the application teams have it available as a day-2 tool on the bastion,
same as every other binary in `bin_dir`. Unlike `openshift-install`/`oc`'s tarballs,
helm's nests the binary under a `linux-amd64/` subdirectory — `extra_opts:
['--strip-components=1', 'linux-amd64/helm']` both flattens it to `{{ bin_dir
}}/helm` and extracts only that one file, so `LICENSE`/`README.md` don't also land
in `bin_dir` alongside every other tool's binary.

`rclone` **is** used by this repo's own `export_backup_from_noobaa`/
`push_backup_to_internal_target`, on the bastion. Confirmed live gap: those two
roles used to download it directly on the bastion itself, which has no internet
route at all — fixed by extracting it here instead, the same as every other tool.
Its zip nests the binary under a versioned subdirectory
(`rclone-v<version>-linux-amd64/rclone`) — `unzip -j`, not `unarchive`'s
`extra_opts`, since that's the exact extraction command those two roles already used
before this fix moved it here.

`oc-mirror`/`mirror-registry` are **not** extracted here — `deploy_mirror_registry`
already extracts those itself directly from `mirror_installers_dir` (unchanged
behavior from before the split).

**`mirror_installers_dir/bastion-rpms` does not arrive via this role/bundle** (as of
2026-11-17) — it ships as its own, separately-transferred `sno-bastion-rpms-*.tar.gz`,
unpacked by `unpack_bastion_rpms_bundle` via `bastion/playbooks/unpack-bastion-rpms.yaml`
instead, so it can be refreshed independently of the much larger main bundle. See
that role's README and staging's `package_bastion_rpms_bundle`.

## Checksum verification before trusting the extracted bundle

Before doing anything else, this role checks for the still-present tar.gz at
`bastion_bundle_tarball_path` (default `~/{{ bastion_bundle_name }}`) and, if found,
its adjacent `.sha256` file (written by `package_bastion_bundle` and carried over
the same way the tar.gz was) — verified with `sha256sum -c`, which fails loudly on
its own if the tar.gz doesn't match. This exists because physical-media and rsync
transfers of a tens-of-GB file have no integrity check of their own: `tar -xzf` can
partially succeed on a truncated or corrupted archive without erroring, so getting
this far (`bastion-resolved-vars.yaml` readable) doesn't by itself confirm the
content inside is intact. Both checks are stat-gated and skip cleanly — not an
error — if the tar.gz was already deleted (e.g. a prior successful run) or no
`.sha256` shipped alongside it; set `bastion_bundle_tarball_path: ''` to skip this
explicitly. For this to actually catch anything, don't delete the tar.gz until
*after* `provision-sno.yaml` completes successfully — see
`package_bastion_bundle`'s README.

### Why the release-content cache handoff exists

oc-mirror v2's exported archive doesn't carry the actual manifest/config/layer blob
content for two synthetic `openshift/*` repos — `openshift/release` (per-component
tags, e.g. `openshift/release:4.22.17-x86_64-cluster-kube-apiserver-operator`) and
`openshift/release-images` (the top-level release payload tag itself, e.g.
`openshift/release-images:4.22.20-x86_64`, confirmed live as a second, separate
instance of the same gap) — only the lightweight tag/revision pointer files.
Confirmed live: without this content already present in `deploy_mirror_registry`'s
`--cache-dir`, its disk-to-mirror step fails immediately with `manifest unknown` on
whichever of these is encountered first, since a fresh cache-dir (all a separate
bastion machine can ever have) can't reconstruct that content from the archive
alone. `stage_mirror_content`'s "Build the cache handoff" task
computes the minimal blob subset needed across both repos (confirmed ~20GiB vs the
full ~60GiB cache in a real run) and `package_bastion_bundle` carries it here as
`release-cache/`, laid out identically to oc-mirror's own
`.oc-mirror/.cache/docker/registry/v2/...` cache structure so it drops straight into
`oc_mirror_cache_dir` with no path translation.

### Why the relay key exists

The bastion needs its own copy of the operator's private key for the one
return-trip rsync push it can originate — `package_staging_bundle`'s backup-export
relay. Unlike the `bastion_transfer_*` push, which runs **from** staging (where this
key already lives on disk), that one runs the other direction.
`package_bastion_bundle` ships the actual key file into the bundle root as
`relay-key`; this role copies it to the fixed path `bastion-resolved-vars.yaml`'s
`ssh_private_key` points at (`~/.ssh/relay_key`) so `package_staging_bundle`'s own
`staging_transfer_ssh_key: "{{ ssh_private_key }}"` default resolves to a real file
without that role needing to know this handoff exists. Not stat-gated/cleaned up
like mirror-content/mirror-installers/release-cache below — it's a single small
file, no disk-usage concern.

The mirror content/installer copies use `ansible.posix.synchronize` (rsync), not
`copy` — the mirror content archive alone is tens of GB, and `copy`'s per-file
checksum comparison means every re-run re-hashes the entire tree just to find nothing
changed. rsync only transfers what's missing or different, so retrying after a
partial/interrupted copy (e.g. the disk-full failure mode below) resumes cheaply
instead of re-verifying everything from scratch.

## Replacing the previous bundle's archive

Every bundle numbers its tars from `mirror_000001.tar`, and the copy into
`mirror_archive_dir` doesn't delete anything. So a new bundle with fewer tars than
the last one used to leave the old higher-numbered tars in place. Disk-to-mirror
then extracted them again, which wasted disk and time and could overlay older
catalog metadata. When a fresh `mirror-content/` is present, this role now first
removes the old `mirror_*.tar`, `bundle-info.json` and `.disk-to-mirror-complete`.

It refuses to do that if the old bundle has a `bundle-info.json` but no
`.disk-to-mirror-complete`, meaning it was never pushed. The new bundle is
probably incremental and depends on it. Push the old bundle first, or re-bundle on
staging with `-e oc_mirror_force_restart=true` and set
`-e mirror_archive_replace_unpushed=true` here. An archive from older automation has
neither file and is just removed.

## Variables

| Variable | Default | Notes |
| --- | --- | --- |
| `bastion_bundle_dir` | `~/sno-deploy` | Where the staging-produced tar.gz was extracted on this host. Must contain `bastion-resolved-vars.yaml`, `mirror-content/`, and `mirror-installers/` at its root. `release-cache/`/`relay-key` are also expected but not fatal if missing. |
| `bin_dir` | `~/.local/bin` | Same convention used by every other role in this repo that manages its own binaries. |
| `bastion_bundle_name` | `sno-bastion-bundle-{{ cluster_name }}.tar.gz` | Same variable name (and default) as `package_bastion_bundle`'s own — must match so this role finds the right `.sha256` file. |
| `bastion_bundle_tarball_path` | `~/{{ bastion_bundle_name }}` | Where the operator copied the staging-produced tar.gz before extracting it. Verified against its adjacent `.sha256` file if both are present — see "Checksum verification" above. Set to `''` to skip. |
| `mirror_archive_dir` | `/opt/mirror-content/archive` | Same variable name (and default) as `deploy_mirror_registry`'s — must match since that's how this role's output reaches that role's input. |
| `mirror_archive_replace_unpushed` | `false` | Replace a previous bundle that was never pushed. Only safe with a full bundle — see "Replacing the previous bundle's archive". |
| `mirror_installers_dir` | `/opt/mirror-installers` | Must match `deploy_mirror_registry`/`configure_bastion_services`'s own default. |
| `mirror_registry_install_dir` | `/opt/mirror-registry` | Same variable name (and default) as `deploy_mirror_registry`'s — only exists here to derive `oc_mirror_cache_dir` below the same way that role does. Override this (not `oc_mirror_cache_dir` directly) if you need to move the install off `/opt`, e.g. onto a bigger volume. |
| `oc_mirror_cache_dir` | `{{ mirror_registry_install_dir }}/oc-mirror-cache` | Must match `deploy_mirror_registry`'s own resolved value — this is where the release-content cache handoff lands, and `deploy_mirror_registry`'s disk-to-mirror push reads `--cache-dir` from the same path. Derived from `mirror_registry_install_dir` specifically so a single override of that var keeps both roles pointed at the same directory — confirmed live as a real failure mode when this used to be an independent literal: overriding only `mirror_registry_install_dir` left this role writing the handoff to the old path while the push read from the new one, reproducing the "manifest unknown" failure the handoff exists to prevent (see `deploy_mirror_registry`/`stage_mirror_content` READMEs). |

**If you're changing `mirror_registry_install_dir`/`oc_mirror_cache_dir` on a bastion
that's already run this role once**, do it *before* that first run, or be aware the
fix alone isn't enough afterward: this role unconditionally deletes
`bastion_bundle_dir/release-cache` (and `mirror-content`/`mirror-installers`) once
it's copied into place (see "Remove the now-redundant..." in `tasks/main.yaml`), on
the assumption the copy landed somewhere this role will keep reading from. If an
earlier run already merged the handoff into a now-stale path and deleted the source,
simply re-running with the corrected var does nothing — the stat guarding the copy
finds no source left in `bastion_bundle_dir` and skips it, leaving the new path
empty. Confirmed live exactly this way during the `mirror_registry_install_dir`
move to a bigger volume: the content wasn't lost, just stranded at the old resolved
`oc_mirror_cache_dir` path from the first run — `rsync -a <old
oc_mirror_cache_dir>/ <new oc_mirror_cache_dir>/` recovers it without re-extracting
the bundle from scratch.

## Prerequisite

Extract the tar.gz `package_bastion_bundle` produced on staging into
`bastion_bundle_dir` *before* running this role — this role only lays out what's
already there, it doesn't itself handle the physical-media or rsync transfer step
(that's staging's job).

## Known gap

No live two-host transfer/unpack has been tested yet (no real bastion/staging pair
available during this restructuring).
