# configure_oadp_backup

## tl;dr

Installs OADP (OpenShift API for Data Protection) and a `DataProtectionApplication`
targeting the in-cluster NooBaa S3 endpoint, backing up stateful data only by
default (see "Backup scope" below).

### To use this correctly:

- Requires `roles/ocp/configure_mcg` to already be installed. This role creates the
  `backup_s3_bucket` NooBaa bucket itself (via an `ObjectBucketClaim`, exact
  `bucketName` not `generateBucketName` — see "Backend: in-cluster NooBaa" below) —
  don't pre-create it separately.
- Default scope is `oadp_backup_scope: stateful` — only `oadp_backup_stateful_namespaces`
  (default `[]`, since this repo doesn't deploy the app team's stack itself) get
  backed up. Full-platform backup (`oadp_backup_scope: platform`) is available but
  opt-in, not the recommended steady state — see "Backup scope" below.
- If the app team runs CloudNativePG (CNPG)-managed Postgres, list that namespace in
  `oadp_backup_cnpg_namespaces`, not `oadp_backup_stateful_namespaces` — see "CNPG-
  managed Postgres" below for why its PV data needs different handling.
- For data to actually leave the node, pair this with
  `roles/ocp/configure_mcg_backup_export`'s offsite-export relay — this role only
  writes backups into the in-cluster NooBaa bucket, it doesn't export them.
- DR restore rehearsal is not automated — see "Not yet included" below.

## Full Details:

## Volume backup mechanism: kopia filesystem backup, not CSI snapshots

`nodeAgent.uploaderType: kopia` (on the `DataProtectionApplication`) plus
`defaultVolumesToFsBackup: true` (on every `Schedule`) means every pod volume is
backed up by Velero's `nodeAgent` DaemonSet walking the live filesystem and uploading
it via kopia — useful for active database/workload instances, not just etcd/API
object backups, and it works without any cloud-provider or CSI snapshot support.

This role deliberately does **not** set `snapshotVolumes: true` on either `Schedule`
(confirmed 2026-12-01: an earlier version did, but it was a no-op) — Velero's `csi`
plugin is enabled on the `DataProtectionApplication`, but nothing here creates a
`VolumeSnapshotClass` labeled `velero.io/csi-volumesnapshot-class: "true"`, and no
`snapshotLocations` are configured. Without either, there's no actual CSI snapshot
target for `snapshotVolumes` to use, so setting it `true` doesn't do anything —
`defaultVolumesToFsBackup`/kopia is the only volume-backup path actually active here.

**Future enhancement, not yet built**: TopoLVM's CSI driver backs its volumes with
LVM thin-pool snapshots, which are near-instant and copy-on-write — likely
meaningfully cheaper/faster than a full kopia file-level walk for large PVs, but this
needs verifying against a live cluster (TopoLVM's `CreateSnapshot` support, and
whether `snapshot-controller`/the CSI snapshotter sidecar are actually deployed by
`lvms-operator`). Wiring this in would mean adding a `VolumeSnapshotClass` for
`topolvm.io` labeled for Velero and a `snapshotLocations` entry on the
`DataProtectionApplication`, then deciding how the CSI-snapshot and kopia-FS-backup
paths should coexist for namespaces with a mix of small and large volumes — don't
just flip `snapshotVolumes: true` back on without that design work, it would silently
no-op again.

## Backend: in-cluster NooBaa

Targets the in-cluster NooBaa S3 endpoint provided by `roles/ocp/configure_mcg` — no
external S3 account, credentials, or network route needed, which also means it works
unmodified on bare metal's fully disconnected network.
Credentials are read directly from the `noobaa-admin` Secret; nothing to supply
locally. Requires `roles/ocp/configure_mcg` to already be installed.

The `backup_s3_bucket` bucket itself is created by this role via an
`ObjectBucketClaim` in `openshift-adp` using an exact `bucketName` (unlike
`configure_lokistack`/`configure_onprem_quay`/`configure_opentelemetry`'s
`generateBucketName` OBCs, which then read back the generated name) — since
`backup_s3_bucket`'s literal value is also referenced directly by
`roles/common/export_backup_from_noobaa` and `roles/ocp/configure_mcg_backup_export`,
an exact name avoids plumbing a generated name through those too. **Confirmed live**:
Velero's `aws` plugin does not create the target bucket itself — without this OBC,
the very first export (`rclone`/Velero both) failed with "directory not found"
against a bucket that was never provisioned.

An external AWS S3 bucket was considered as an alternative backend early on, but
dropped: once `configure_mcg` was adopted on both providers (not just bare metal),
there was no longer a case where the in-cluster NooBaa endpoint wasn't already
available, and an external-S3 option only actually worked on the AWS test loop
anyway (reachable there via an S3 VPC Gateway Endpoint, not a real internet route —
bare metal has no equivalent and no internet route at all). Don't reintroduce an
`aws` backend option without re-solving that reachability problem.

## Default backup schedule

Once the `DataProtectionApplication` is applied and its `velero` Deployment is
ready, this role creates a Velero `Schedule` CR (`oadp_backup_schedule_name`,
default `{{ cluster_name }}-daily-backup`) once daily at `oadp_backup_schedule_cron`
(default `0 2 * * *`, 02:00), each backup retained for `oadp_backup_ttl` (default 30
days).

This is a general-purpose baseline, not a customer-confirmed SLA: it assumes no
stated RPO/RTO target tighter than "once a day, keep a month of restore points."
Override the `oadp_backup_*` defaults per environment once real RPO/RTO targets are
agreed, and add additional `Schedule` CRs (e.g. a tighter-cadence schedule scoped to
specific application namespaces) if a workload needs better than 24h RPO.

## Backup scope: stateful data only (default), full platform (opt-in)

This whole cluster is provisioned via IaC (this repo) — re-creating Operators,
Subscriptions, Deployments, etc. via a Velero restore is redundant; the only thing
IaC can't regenerate is actual stateful bytes. `oadp_backup_scope: stateful`
(default) backs up only `oadp_backup_stateful_namespaces`' PV data
(`includeClusterResources: false`) — defaults to `[]`, since this repo doesn't deploy
RabbitMQ/Postgres/Keycloak itself (the application team's own stack does) and so
doesn't know which namespace(s) hold their data; add them per-environment once
known. `openshift-storage` (NooBaa's own
PV-pool PVC) is deliberately never included here — backing up the volume that backs
the backup bucket itself via Velero/kopia would be circular; NooBaa's object data is
handled by `roles/common/export_backup_from_noobaa`'s offsite-export relay instead.

`oadp_backup_scope: platform` restores the previous behavior — every namespace
(`excludedNamespaces: oadp_backup_excluded_namespaces`), cluster resources included.
Useful for a one-off full-state snapshot before a risky change, but not the
recommended steady-state default now that stateful-only scope exists.

## CNPG-managed Postgres

CloudNativePG's own Barman Cloud backup already owns the Postgres PV data path with
continuous WAL archiving, giving true point-in-time recovery — a second, uncoordinated
Velero/kopia snapshot of the same live PGDATA volume is redundant at best and, absent
any coordination with CNPG's own checkpoint/WAL state, not guaranteed to be
application-consistent at worst. So `oadp_backup_cnpg_namespaces` gets its own
`Schedule` (`cnpg-schedule.yaml.j2`, `{{ oadp_backup_schedule_name }}-cnpg`) with
`snapshotVolumes`/`defaultVolumesToFsBackup: false` — it backs up everything else in
the namespace (Secrets, ConfigMaps, the CNPG `Cluster` CR itself) for faster redeploy,
but never touches the Postgres PV. `schedule.yaml.j2`'s normal stateful Schedule also
excludes any namespace listed here, so the same PV can't end up double-backed-up by
both.

This implies an ask of the application team, not something this role can configure on
their behalf (this repo doesn't deploy or manage CNPG — see CLAUDE.md): point CNPG's
own Barman Cloud target at the same in-cluster NooBaa endpoint this role already uses,
then hand us that bucket name so it can be added to `export_backup_from_noobaa`'s
`backup_export_buckets` list — otherwise CNPG's PITR backups exist in-cluster but
never leave the node, defeating the point of the offsite-export relay.

## Triggering an ad-hoc backup or restore

`roles/ocp/trigger_oadp_backup` (`bastion/playbooks/trigger-backup.yaml`) forces a
one-off backup immediately, instead of waiting for the daily `Schedule`.
`roles/ocp/trigger_oadp_restore` (`bastion/playbooks/trigger-restore.yaml`) restores
from a named backup — use `trigger_oadp_restore_namespace_mapping` for a DR rehearsal
that doesn't overwrite a still-live namespace. Neither role verifies application
health after restoring — only Velero's own reported phase; confirm the application
actually comes back correctly yourself.
