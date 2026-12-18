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

   Refresh bundles are incremental — they carry only content no earlier packaged
   bundle did — so apply every bundle, in order. If one was skipped or the bastion
   was rebuilt, re-stage with `-e oc_mirror_force_restart=true` for a full bundle.
   The bastion checks this. `mirror-refresh.yaml` stops if an incremental bundle
   arrives at a cache with no record of an earlier push, or if the previous bundle
   was never pushed.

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
the `ClusterVersion` to report `Completed` at the target version (image pruning is
optional and off by default — see [`roles/ocp/sno_upgrade`](../bastion/roles/ocp/sno_upgrade/README.md)).

### 1d. Reclaim mirror-registry space (optional, after the upgrade completes)

```bash
ansible-playbook prune-mirror-registry.yaml \
  -e '{"prune_mirror_registry_openshift_versions": ["<previous-version>"]}'
# review the printed delete list and estimated space freed, then:
ansible-playbook prune-mirror-registry.yaml \
  -e '{"prune_mirror_registry_openshift_versions": ["<previous-version>"]}' \
  -e prune_mirror_registry_confirm=true
```

Deletes the superseded release from the bastion's mirror registry; it refuses to
delete the running or target version. Run it from the extracted bundle's
`bastion/playbooks`, so it uses the same workspace and cache as the disk-to-mirror push.
Space returns once Quay garbage-collects, after the time machine window
(`mirror_registry_tag_expiration`, default `3d`). See
[`roles/common/prune_mirror_registry`](../bastion/roles/common/prune_mirror_registry/README.md).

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

#### Operators that can't skip channels

OLM won't move a Subscription across a minor it has no upgrade path over, and doesn't
report an error — the version just doesn't change. When a bump crosses more than the
operator supports in one step, list the intermediate channels in
`operator_catalog.<key>.upgrade_path`; they are mirrored and applied in order, and the
run fails before changing anything if one is missing.

| Operator (`operator_catalog` key) | Per step | Notes |
|---|---|---|
| Quay (`quay`) | 1 minor | waits for the `QuayRegistry` after each step |
| ODF (`odf`) | 1 minor | all sub-packages follow the same path; bump together with the OCP hop |
| LVMS (`lvms`) | 1 minor (assumed) | channels track OCP minors; bump together with the OCP hop |
| Loki + Logging (`logging`, `loki`) | up to 2 minors | one shared `logging.upgrade_path`; both channels must match; Loki is moved first, then Logging, at each step |

For an OCP multi-hop (§1), bump ODF and LVMS one minor with each OCP hop rather than
all at once at the end. Operators with a single channel (OADP, OTel, Tempo, MetalLB,
Grafana, the application-team operators) need none of this. See
[`roles/common/upgrade_operator_channels`](../bastion/roles/common/upgrade_operator_channels/README.md).

### Adding a new operator (not just bumping a channel)

This applies equally whether the operator is being added at first install or bolted
on later — there's no separate "initial install" procedure, since `stage_mirror_content`
re-renders the same `oc_mirror_operator_packages` list (built-ins + extras) on every
`stage-and-package.yaml` run regardless of whether a cluster exists yet.

1. Add an entry to `oc_mirror_operator_packages_extra` in
   `staging/inventory/inventory.yaml`'s `vars:` block — **don't** edit
   `stage_mirror_content`'s own `defaults/main.yaml` just to add one operator. Same
   shape as the built-in list: a bare string for the catalog default, or a `{name,
   channel, catalog?}` dict to pin a specific channel/non-default catalog. Pin an
   explicit `channel` — see `stage_mirror_content`'s README "Operator packages
   mirrored" for why omitting it mirrors far more than intended.
   ```yaml
   oc_mirror_operator_packages_extra:
     - { name: rhods-operator, channel: stable }
   ```
2. Follow steps 2–4 above (re-mirror on staging, copy the bundle, `mirror-refresh.yaml`
   on the bastion) — identical to a channel bump. `mirror-refresh.yaml` re-applies the
   IDMS/ITMS and re-creates the `redhat-operators`/`certified-operators`/etc.
   `CatalogSource`s, which is what actually makes the new package resolvable via OLM.
3. If a cluster already exists, confirm the package is now visible:
   ```bash
   oc get packagemanifest <new-operator-name>
   ```
   There is no step 5 for an operator this repo doesn't already have a
   `roles/ocp/configure_*` role for — mirroring it only makes it available to OLM via
   the usual `Subscription`/`OperatorGroup` you create yourself (or the application
   team's own tooling creates); it doesn't install or configure anything.

#### Avoiding IDMS/ITMS conflicts with operators mirrored outside this pipeline

A customer may already have their own `ImageDigestMirrorSet`/`ImageTagMirrorSet`
objects for operators mirrored through a separate process this repo doesn't know
about (e.g. hand-mirrored OCP AI/RHODS content — see the worked example this section
used to field as a one-off question). Two things make this safe, and one thing to get
right:

- **IDMS/ITMS are cluster-scoped and additive.** The Machine Config Operator merges
  the mirror rules from *every* `ImageDigestMirrorSet`/`ImageTagMirrorSet` object on
  the cluster into one rendered `/etc/containers/registries.conf` — it does not matter
  how many separate objects exist, as long as each has its own `metadata.name`. This
  repo's automation never touches, lists, or needs to know about any IDMS/ITMS object
  it didn't create itself.
- **This repo's own generated objects use fixed names and are only ever re-applied in
  place, never deleted/recreated.** `configure_mirror_catalog_sources` always applies
  the same two files — `idms-oc-mirror.yaml`/`itms-oc-mirror.yaml` — that oc-mirror v2
  itself regenerates on every `deploy_mirror_registry` push. The object's
  `metadata.name` inside those files follows oc-mirror's own deterministic naming
  (confirm the exact value with `oc get imagedigestmirrorset,imagetagmirrorset` once a
  cluster exists — expect something consistently named across runs, not a random
  suffix). **The one real way to create a conflict is naming a customer-managed
  IDMS/ITMS object with that same name** — don't reuse whatever name `oc get
  imagedigestmirrorset` shows for this repo's own object when hand-rolling one for
  something else.
- **Prefer folding an operator into this pipeline (step 1 above) over hand-rolling a
  separate IDMS/ITMS for it**, whenever the operator needs to stay in sync with this
  repo's ongoing upgrade/refresh flow (channel bumps, OCP version bumps,
  `mirror-refresh.yaml` re-runs). A manually-created IDMS/ITMS outside this pipeline
  has no automated refresh at all — it's correct only until whatever one-off mirror
  run produced it goes stale. Reserve a hand-rolled IDMS/ITMS for content that is
  genuinely mirrored by a completely separate, customer-owned process this repo will
  never manage.

---

## Known limitations

- No automated pre-check that the OCP target version's release content actually
  finished mirroring before `sno_upgrade` triggers the `ClusterVersion` change —
  confirm `mirror-refresh.yaml` completed successfully first.
- Post-upgrade image pruning in `sno_upgrade` is off by default (the integrated
  registry it targets is disabled on bare metal). The bastion's mirror registry is
  pruned separately (§1d); `roles/ocp/configure_onprem_quay`'s application images are
  governed by its own retention policy, not by upgrades (see its README "Image
  retention").
- Multi-hop OCP upgrade sequencing (§1, "Multi-hop jumps") has to be worked out
  against the target version's release notes each time — nothing here automates
  discovering the required hop sequence.
