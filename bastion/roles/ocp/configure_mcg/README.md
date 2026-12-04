# configure_mcg

## tl;dr

Installs the ODF operator and deploys Multicloud Object Gateway (MCG/NooBaa) in
**standalone mode** — S3-compatible object storage for this SNO deployment, without
Ceph.

### To use this correctly:

- Must run after `configure_lvms` (see "Hard dependency" below).
- Mirroring `odf-operator` alone is not enough — `staging/roles/common/
  stage_mirror_content`'s `oc_mirror_operator_packages` must also list every
  ODF 4.22 sub-operator package (`ocs-operator`, `mcg-operator`,
  `rook-ceph-operator`, `odf-csi-addons-operator`, `cephcsi-operator`,
  `odf-dependencies`, `odf-prometheus-operator`, `recipe`, `ocs-client-operator`,
  `ocs-tls-profiles`, `odf-external-snapshotter-operator`), or the Subscription
  fails with `constraints not satisfiable: ... requires an operator with package:
  ocs-tls-profiles` (confirmed live) — see "Why odf-operator needs so many
  sub-packages mirrored" below.

## Full Details:

## Why standalone MCG instead of full ODF/Ceph

The target hardware already has RAID5 providing disk redundancy. Full ODF/Ceph with
Ceph's own 3x replication on top of that is redundant operational and capacity
overhead for a true single-node cluster that already has disk-level protection, and
isn't implemented anywhere in this repo. This role deploys a `StorageCluster` CR with
`spec.multiCloudGateway.reconcileStrategy: standalone` — the supported "MCG-only"
mode, which deploys only NooBaa, never a `CephCluster` — backed by a plain PVC that
`configure_lvms` already provisions. See also
[`docs/architectural-decisions.md`](../../../docs/architectural-decisions.md) for the
broader storage topology discussion.

## Hard dependency: `configure_lvms`

This role must run **after** `roles/ocp/configure_lvms`. `mcg_backing_storage_class`
defaults to `configure_lvms`'s Retain-policy StorageClass (`lvms_retain_storage_class_name`,
default `vg1-retain`) — standalone NooBaa's default backing store is a PV-pool, i.e.
it needs an existing StorageClass capable of satisfying a PVC request, and LVMS is
the only operator this repo installs that provides one for true SNO. Retain, not the
shared Delete-reclaim `vg1` default, since this PV-pool holds the actual bytes for
every S3 bucket in the cluster (including OADP's own backups), with no separate
durable copy elsewhere. Confirmed live: this previously fell back to the shared
Delete-policy `vg1` default instead.

## What it does

1. Installs the ODF operator and waits for `odf-operator-controller-manager` to be
   ready.
2. Enables the `odf-console` plugin on the cluster `Console` operator config — see
   "Enabling the odf-console plugin" below.
3. Labels the SNO node `cluster.ocs.openshift.io/openshift-storage=''` — required for
   NooBaa's pods to schedule, even in standalone mode (confirmed live; `ocs-operator`
   uses the same node-selection logic regardless of `reconcileStrategy`).
4. Waits for the `StorageCluster` CRD to report `Established` — see "StorageCluster
   CRD race" below.
5. Applies a `StorageCluster` CR with `spec.multiCloudGateway.reconcileStrategy:
   standalone`, and waits for `StorageCluster.status.phase == Ready`.
6. Waits for the `NooBaa` CR `ocs-operator` creates from that `StorageCluster` to
   reach `status.phase == Ready`.
7. Waits for the default `BackingStore` CR `ocs-operator` auto-creates from that
   `NooBaa`, then bumps its pod compute resources — see "Backing-store compute
   resources" below.
8. Creates a second, correctly-sized `BackingStore` and repoints the default
   `BucketClass` at it — see "Backing-store sizing" below.
9. Reads the operator-generated `noobaa-admin` Secret and the NooBaa S3 `Route`, then
   exposes `mcg_s3_endpoint`, `mcg_s3_access_key`, `mcg_s3_secret_key` as facts on
   `localhost` (same `delegate_to: localhost` / `delegate_facts: true` pattern
   `deploy_mirror_registry` uses for `mirror_registry_ca_cert`), for downstream roles
   such as `configure_mcg_backup_export` and any application that needs S3 storage.

## Variables

| Variable | Default | Notes |
|---|---|---|
| `mcg_channel` | `"{{ operator_catalog.odf.channel }}"` | The `odf-operator` package's channel — single source is `operator_catalog.odf.channel` in `staging/inventory/inventory.yaml`, shared with every ODF sub-package's mirrored pin — see "Why odf-operator needs so many sub-packages mirrored" below. |
| `mcg_backing_pvc_size` | `500Gi` | Size for the second, correctly-sized `BackingStore` this role creates and repoints the default `BucketClass` at — see "Backing-store sizing" below. Must fit under the RAID5 array's usable capacity alongside other LVMS-backed PVs — override per-environment. |
| `mcg_sized_backing_store_name` | `mcg-sized-backing-store` | Name of that second `BackingStore` — this role's own, not `ocs-operator`-generated, so safe to set directly. |
| `mcg_backing_storage_class` | `"{{ lvms_retain_storage_class_name \| default('vg1-retain') }}"` | Defaults to `configure_lvms`'s Retain-policy StorageClass, not the shared `vg1` (Delete) default — see "Hard dependency" above. Passed as `spec.multiCloudGateway.dbStorageClassName` on the `StorageCluster` CR. |
| `mcg_backing_store_memory_request` / `_limit` | `1Gi` / `2Gi` | Pod compute resources for the default BackingStore's pv-pool pods — see "Backing-store compute resources" below. Placeholder values, not yet tuned against real workload. |
| `mcg_backing_store_cpu_request` / `_limit` | `200m` / `1` | Same placeholder caveat as the memory values above. |

## Why `odf-operator` needs so many sub-packages mirrored

ODF has shipped as a meta-operator since 4.19 — `odf-operator`'s own Subscription
installs these sub-operator packages via its own generated Subscriptions at
install time, not as static CSV dependencies `oc-mirror` can resolve and mirror
transitively ahead of time. Confirmed live: mirroring only `odf-operator` left the
`odf-dependencies` bundle's own requirement for `ocs-tls-profiles` unsatisfiable,
since that package was never in the mirrored catalog at all — OLM's resolver had
nothing to find. `odf-multicluster-orchestrator` (Metro-DR/Regional-DR) and
`local-storage-operator` (Ceph local-disk PV provisioning) are deliberately left
out of the mirrored set — neither applies to this role's standalone-MCG mode, which
never creates a `CephCluster` CR (the `StorageCluster` this role does create sets
`spec.multiCloudGateway.reconcileStrategy: standalone`, which tells `ocs-operator` to
skip Ceph entirely). This sub-package list is sourced
from community mirroring guides and a GitHub PR description, not a primary Red Hat
CSV dependency manifest (Red Hat's downstream ODF bundle isn't publicly browsable)
— re-verify against `oc-mirror list operators --v1 --catalog
registry.redhat.io/redhat/redhat-operator-index:v4.22 --package odf-operator` (and
actually completing an install) once a live mirror/cluster is available, and watch
for this list changing on an `openshift_version` bump.

**Don't trim this list for standalone-MCG mode, even though several entries
(`rook-ceph-operator`, `cephcsi-operator`, `ocs-client-operator`, `recipe`,
`odf-csi-addons-operator`, `odf-external-snapshotter-operator`,
`odf-prometheus-operator`) sound Ceph/StorageCluster-specific.** Confirmed from
`odf-operator`'s own source (`controllers/subscription_controller.go`,
`red-hat-storage/odf-operator`): it loads a fixed `pkgs-config` ConfigMap and
subscribes to every listed sub-operator package unconditionally — there's no
branching on `StorageSystem` kind or MCG-vs-Ceph mode. The package list is baked in
per-ODF-version at build time, not computed from which CRs actually get created
afterward. So even in standalone-MCG mode, `odf-operator` still requests a
Subscription for every one of these — their workload-level CRs (e.g. `CephCluster`)
just never get created, but the package-level Subscription is still required for
install to succeed at all. Removing any of them reproduces the exact
`ConstraintsNotSatisfiable` bug this list was added to fix.

## Enabling the odf-console plugin

The OCP Console doesn't surface any ODF UI (Object Storage overview, bucket
management, etc.) unless the `odf-console` `ConsolePlugin` the operator ships is
explicitly added to `spec.plugins` on the cluster `Console` operator config
(`operator.openshift.io/v1 Console/cluster`) — not done automatically by installing
the operator alone. There was no code for this anywhere in the repo; the previous
workaround was a one-off `oc patch consoles.operator.openshift.io` run by hand.
`spec.plugins` is a plain list with no merge key, so a patch setting it directly would
silently replace the whole list — this role reads the current list first and only
adds `odf-console` if it isn't already present, so it won't clobber a plugin some
other role or an operator enables later. `Console` is a CRD-backed aggregated-API
type, which doesn't support `merge_type: strategic-merge` — confirmed live (customer
hit a 415 Unsupported Media Type) — so this patch uses `merge_type: merge` (RFC 7386)
instead.

Enabling this plugin is independent of standalone-MCG vs. full Ceph mode — it affects
what UI appears in the Console, not what `ocs-operator` deploys — so it doesn't
change the "Storage Cluster" dashboard gap described in
[`docs/bare-metal-architecture.md`](../../../docs/bare-metal-architecture.md) §6 (that
dashboard is Ceph-specific regardless of which console plugins are enabled).

## StorageCluster CRD race

Confirmed live: the operator Deployment going `Ready` doesn't mean OLM has finished
registering the CSV's CRDs with the API server yet — applying `StorageCluster`
immediately afterward failed with "no matches for kind StorageCluster", and simply
rerunning the playbook (by which point the CRD had settled) succeeded. Rather than
rely on a rerun, this role now waits for the `storageclusters.ocs.openshift.io` CRD's
own `Established` condition before applying the CR — the standard Kubernetes signal
that a CRD is fully registered and ready to accept objects.

## Backing-store compute resources

NooBaa's default pv-pool pods come up with small built-in CPU/memory requests —
too small once the backing store carries real bucket traffic (LokiStack chunks,
Tempo blocks, Quay's registry storage, OADP backups all land here). There was no
code for this anywhere in the repo; the previous workaround was a one-off `oc patch`
against the auto-created `noobaa-default-backing-store` `BackingStore` CR. This role
now waits for that CR to exist (created by `ocs-operator` once `NooBaa` is Ready,
not something this role creates itself), then patches only
`spec.pvPool.resources.requests`/`.limits`' `memory`/`cpu` keys — leaving the
`storage` request, `storageClass`, and `numVolumes` fields `ocs-operator` manages
alone (a merge patch only touches the keys present in the patch body, so the rest of
`resources`/`pvPool` is untouched). `BackingStore` is a CRD, which doesn't support
`merge_type: strategic-merge` — confirmed live (customer hit a 415 Unsupported Media
Type) — so this patch uses `merge_type: merge` (RFC 7386) instead.

**Deliberately not bundled with backing-store sizing** (see "Backing-store sizing"
below): `spec.pvPool.resources.requests.storage` is also part of this same struct,
but changing it after the pv-pool's `StatefulSet` already exists would hit
Kubernetes' immutable `volumeClaimTemplates` restriction — resizing the storage
request needs a different approach than CPU/memory, which `ocs-operator` can roll out
as a normal pod update.

## Backing-store sizing

`ocs-operator` auto-creates the default `BackingStore` (`noobaa-default-backing-store`)
with its pv-pool PVC hardcoded at 50Gi — confirmed live (`oc get backingstores.noobaa.io
-n openshift-storage -o yaml`). `StorageCluster.spec.multiCloudGateway` exposes no
field to override this (confirmed by reading `ocs-operator`'s CRD and this role's own
`templates/storagecluster.yaml.j2`), and the immutable-`volumeClaimTemplates`
restriction above rules out resizing that PVC in place.

This role works around both by creating a *second* `BackingStore`
(`templates/backingstore-sized.yaml.j2`, sized from `mcg_backing_pvc_size`, with the
same `mcg_backing_store_*` compute-resource vars as the default `BackingStore`'s patch
above set directly in its spec at creation — no separate merge-patch task needed since
this role owns the whole object) and repointing the default `BucketClass`'s
`spec.placementPolicy.tiers[0].backingStores`
at it instead of the 50Gi one — a JSON merge patch (`merge_type: merge`) replaces that
list wholesale, which is what triggers NooBaa's own background data-evacuation off
the old store onto the new one. The default `BucketClass`'s name isn't hardcoded
(`ocs-operator` generates it, same as the default `BackingStore`) — this role finds it
by searching for whichever `BucketClass` currently references
`noobaa-default-backing-store`, rather than assuming the conventional
`noobaa-default-bucket-class` name.

The old 50Gi `BackingStore`/PVC is deliberately left in place, not auto-deleted:
NooBaa doesn't expose a confirmed "evacuation complete" status condition to safely
gate an automated delete on (see "Known gaps"). This is the same
`BackingStore`/`BucketClass` capacity-migration pattern NooBaa documents for live
capacity expansion generally, applied here once at deploy time instead.

An earlier branch (`aws-backport`) solved this differently, by deploying a bare
`NooBaa` CR directly with `manualDefaultBackingStore: true` plus its own
`noobaa-backingstore.yaml.j2`/`noobaa-bucketclass.yaml.j2` templates controlling the
default `BackingStore`'s size from creation. That approach no longer applies here:
this branch (and `bare-metal`/`bare-metal-refactor`) already moved to the
`StorageCluster`-driven standalone-MCG design in a separate, deliberate change (see
git history for "Fix configure_mcg to deploy standalone MCG via StorageCluster, not a
bare NooBaa CR") — don't revert to the bare-`NooBaa`-CR pattern to "simplify" this.

## Known gaps / verify against a live cluster

- **Evacuation completion isn't tracked**: no code here waits for or confirms the old
  50Gi `BackingStore`'s data has actually finished migrating to the sized one before
  the role completes — `NooBaa`/`BackingStore` status fields for this weren't found
  in the CRD; verify against a live, data-bearing cluster and revisit if a reliable
  signal exists.
- **Orphaned 50Gi BackingStore cleanup is manual**: once evacuation is confirmed
  complete (see above), the old `noobaa-default-backing-store` BackingStore and its
  PVC can be deleted by hand to reclaim the 50Gi — not automated, for the same reason.
- **Backing-store compute values**: `mcg_backing_store_*_request`/`_limit` are
  placeholders, not confirmed against real workload on a live cluster — the customer's
  own fix was a one-off patch without captured values.
- **S3 Route name**: assumed to be `s3` in `openshift-storage` (NooBaa's standard
  generated route) — confirm once the operator is actually installed.
