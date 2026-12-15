# Cluster Upgrades Runbook

This is the operational runbook for upgrading the platform — both the OCP version
itself and individual operators. For the disconnected-mirroring architecture behind
this, see [`bare-metal-architecture.md`](bare-metal-architecture.md) §7 (Disconnected
mirroring). All commands below run from `bastion/playbooks` unless stated otherwise,
and assume `-i ../inventory/inventory.yaml` on every `ansible-playbook` invocation
(omitted below for brevity). Staging-side commands run from `staging/playbooks` with
`-i ../inventory/inventory.yaml`.

## Overview: one single source for every version/channel

`staging/inventory/inventory.yaml` is the single source for both kinds of upgrade:

| Concern | Variable | Consumed by |
|---|---|---|
| OCP version | `openshift_version` | `stage_mirror_content` (what gets mirrored), `sno_upgrade` (the upgrade target) |
| Operator channel | `operator_catalog.<key>.channel` | `stage_mirror_content` (what gets mirrored), the matching `roles/ocp/configure_*` role's `Subscription` |

Both upgrade paths below follow the same shape: bump the value here, re-mirror it to
the bastion, then trigger the actual upgrade.

---

## 1. Upgrading the OCP version

### 1a. Bump the target and re-mirror

1. Edit `openshift_version` in `staging/inventory/inventory.yaml` to the target
   version.
2. On staging:
   ```bash
   cd staging/playbooks
   ansible-playbook stage-and-package.yaml
   ```
   This mirrors the new release and resolves its exact release-image digest (see
   "Why the digest, not just the version" below) into the bundle.
3. Physically copy/rsync the freshly-packaged bundle to the bastion (same handoff as
   initial install — see `staging/README.md`).
4. On the bastion:
   ```bash
   cd bastion/playbooks
   ansible-playbook mirror-refresh.yaml
   ```
   Pushes the new release content into the bastion's mirror registry and refreshes
   `openshift_version` on the bastion itself.

### 1b. Back up before upgrading

```bash
ansible-playbook trigger-backup.yaml
```

SNO has no second control-plane node to fail over to — see
[`backup-and-recovery.md`](backup-and-recovery.md). If the upgrade fails partway, the
recovery path is restoring this backup, not an in-place rollback.

### 1c. Trigger the upgrade

```bash
ansible-playbook upgrade-sno.yaml -e sno_upgrade_confirm=true
```

Add `-e '{"sno_upgrade_ack_keys": ["<ack-key-1>", "<ack-key-2>"]}'` if the target
version's release notes call for acknowledging one or more removed-API/known-issue
gates (check the release notes for `ack-*` ConfigMap keys before running). Waits for
the `ClusterVersion` to report `Completed` at the target version, then prunes
superseded release/operator images (disk-constrained, single-node, fixed RAID5 pool —
see [`roles/ocp/sno_upgrade`](../bastion/roles/ocp/sno_upgrade/README.md)).

### Why the digest, not just the version

This cluster is fully disconnected on both providers — it has no route to
`api.openshift.com`, so `ClusterVersion`'s own update graph never populates, and it
can't resolve a bare version string to a release image on its own. `stage-and-package.yaml`
queries the *public* update graph directly from staging (which has real internet
access) for the exact release image digest matching `openshift_version`, and carries
it to the bastion alongside every other install-time binary. `sno_upgrade` uses that
digest directly, bypassing the graph-resolution problem entirely. See that role's
README "Resolving the release image digest" for the one known gap (a version too new
to be in the public graph yet) and its manual override.

### Multi-hop jumps (including the eventual OCP 4→5 jump)

Red Hat's supported upgrade graph sometimes requires landing on a specific z-stream
before a channel/major-version jump becomes available. Treat each hop as a full
repeat of 1a–1c (don't try to skip straight to the final target if the graph doesn't
support it) — confirm the exact required hop sequence against the target version's
release notes at the time of the upgrade.

---

## 2. Upgrading an operator's version

Operators are not upgraded through `sno_upgrade` — OLM (`installPlanApproval:
Automatic` on every `Subscription` this repo creates) upgrades an operator's version
automatically within its current channel the moment a newer CSV appears there. The
only thing that needs driving manually is a **channel** change.

1. Edit the relevant `operator_catalog.<key>.channel` entry in
   `staging/inventory/inventory.yaml` (e.g. `loki: { channel: stable-6.8 }`).
2. On staging:
   ```bash
   cd staging/playbooks
   ansible-playbook stage-and-package.yaml
   ```
3. Physically copy/rsync the bundle to the bastion, same as above.
4. On the bastion:
   ```bash
   cd bastion/playbooks
   ansible-playbook mirror-refresh.yaml
   ```
   This also re-applies the mirrored `CatalogSource` manifests
   (`configure_mirror_catalog_sources`) — without this, the cluster would keep
   resolving against the stale catalog index from whenever it was last applied, and
   the new channel would never actually become visible to OLM. See
   [`roles/ocp/configure_mirror_catalog_sources`](../bastion/roles/ocp/configure_mirror_catalog_sources/README.md)
   "Re-running after a mirror refresh".
5. Re-run the specific `configure-*.yaml` playbook for that operator, tag-scoped so
   nothing else is touched, e.g.:
   ```bash
   ansible-playbook configure-storage.yaml --tags configure_lvms
   ansible-playbook configure-logging.yaml --tags configure_lokistack
   ```
   This re-applies the `Subscription` with the new channel; OLM takes it from there.

Confirm it landed:

```bash
oc get subscription <name> -n <namespace> -o jsonpath='{.spec.channel}'
oc get csv -n <namespace>
```

### Adding a new operator (not just bumping a channel)

Set `oc_mirror_operator_packages_extra` in `staging/inventory/inventory.yaml` instead
of editing `stage_mirror_content`'s own defaults, then follow steps 2–4 above. There
is no step 5 for a brand-new operator this repo doesn't already have a
`roles/ocp/configure_*` role for — mirroring it only makes it available to OLM, it
doesn't install or configure it.

---

## Known limitations

- No automated pre-check that the OCP target version's release content actually
  finished mirroring before `sno_upgrade` triggers the `ClusterVersion` change —
  confirm `mirror-refresh.yaml` completed successfully first.
- No automated retention/garbage-collection for `roles/ocp/configure_onprem_quay`'s
  application-image registry — only the cluster's own internal registry is pruned
  after an OCP upgrade. See `sno_upgrade`'s README.
- Multi-hop OCP upgrade sequencing (§1, "Multi-hop jumps") has to be worked out
  against the target version's release notes each time — nothing here automates
  discovering the required hop sequence.
