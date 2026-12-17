# Backup and Recovery Runbook

This is the operational runbook for the platform's backup, export, and restore
processes. For the architecture
behind these processes, see
[`bare-metal-architecture.md`](bare-metal-architecture.md) §8 (Backup, DR & external
export) and [`high-level-design.md`](high-level-design.md) §4. All commands below run
from the bastion's `bastion/playbooks` directory unless stated otherwise, and assume
`-i ../inventory/inventory.yaml` on every `ansible-playbook` invocation (omitted below
for brevity).

## Overview: two independent protections

| Concern | Protects against | Mechanism |
|---|---|---|
| In-cluster backup/restore | Accidental deletion, configuration drift, application-level failure | OpenShift API for Data Protection (OADP/Velero), backing up to the in-cluster object store |
| External export | Total node/chassis loss (hardware RAID5 only protects against a single disk failing) | Periodic/on-demand relay of that same backup data off the bastion |

These are separate processes with separate schedules — a backup existing in-cluster
does not mean it has left the node yet.

---

## 1. Routine backup (automatic, no action needed)

A Velero `Schedule` runs unattended once OADP is configured
(`configure-backup-dr.yaml`, part of `full-bastion-setup.yaml`) — by default, once a
day at 02:00, retaining 30 days of restore points. Confirm it's running:

```bash
oc get schedule -n openshift-adp
oc get backups -n openshift-adp --sort-by=.metadata.creationTimestamp
```

By default this backs up only the namespace(s) listed in
`oadp_backup_stateful_namespaces` (`staging/inventory/inventory.yaml`) — the
cluster's platform components are IaC-provisioned and don't need backing up, only
the application's actual stateful data does. If that list is empty, **every**
namespace's resources get backed up (Velero treats an empty namespace filter as "no
filter," not "none") — confirm it's set once the application's namespace(s) are
known.

## 2. On-demand backup

Force a backup immediately, instead of waiting for the schedule — useful
before a risky change, or before testing the export step below:

```bash
ansible-playbook trigger-backup.yaml
```

Waits for the triggered `Backup` to reach `Completed` and fails with a pointer to
`oc describe backup` if it doesn't. See
[`roles/ocp/trigger_oadp_backup`](../bastion/roles/ocp/trigger_oadp_backup/README.md).

## 3. Export backups off the bastion

Backups above live in the cluster's own object store — they're still on the same
physical node. This step moves that data off the bastion, protecting against total
node loss. Run it periodically or on-demand:

```bash
ansible-playbook export-backup.yaml
```

The egress path is controlled by `backup_egress_mode` (`staging/inventory/inventory.yaml`):

- **`media`** (default): stages data at `/opt/backup-export` on the bastion; a human
  physically copies it to removable media from there. No further automation.
- **`internal`**: pushes the staged data directly to an S3-compatible backup system
  the customer already runs on the same disconnected network — no internet route
  needed.
- **`network`** / **`both`**: packages the staged data for the trip back to the
  staging host (the only host with real internet), which relays it to a genuine
  external S3 target. Requires a second step on staging:
  ```bash
  # on the staging host, after physically copying the bastion's packaged bundle there
  cd staging/playbooks
  ansible-playbook receive-backup.yaml -i ../inventory/inventory.yaml
  ```
  Unlikely to apply on a fully disconnected production site — confirm this path is
  actually available before relying on it.

**Automating `media`/`internal`**: `configure_scheduled_backup_export` (part of
`configure-backup-dr.yaml`) installs an in-cluster `CronJob` that SSHes to the
bastion and runs `export-backup.yaml` automatically, so this step doesn't require a
human to remember to run it. `network`/`both` must stay a manual, human-triggered run
(see that role's README for why). Confirm the schedule:

```bash
oc get cronjob -n openshift-adp
```

## 4. Restore from a backup

**For a rehearsal** (practicing a restore without touching a still-live namespace),
restore into a renamed namespace:

```bash
oc get backups -n openshift-adp   # pick a Backup name
ansible-playbook trigger-restore.yaml \
  -e trigger_oadp_restore_backup_name=<backup-name> \
  -e '{"trigger_oadp_restore_namespace_mapping": {"<app-namespace>": "<app-namespace>-restore-test"}}'
```

**For a real restore** (actual data loss, restoring into the original namespace),
omit the namespace mapping:

```bash
ansible-playbook trigger-restore.yaml -e trigger_oadp_restore_backup_name=<backup-name>
```

Waits for the `Restore` to reach `Completed` and fails with a pointer to
`oc describe restore`/Velero's logs if it doesn't. **This only confirms Velero's own
reported phase** — verify the application actually comes back healthy with the
restored data yourself afterward.

## 5. Restoring after total node loss

This is the scenario external export (step 3) protects against: the node (and its
NooBaa instance, and every `Backup`/`Restore` CR) is gone, so step 4 has nothing to
restore from until the exported data is brought back.

1. Reinstall the cluster via the normal disconnected pipeline (`provision-sno.yaml`,
   or the full `full-bastion-setup.yaml` rollout) and re-run `configure-backup-dr.yaml`
   so a fresh OADP/NooBaa instance exists.
2. Retrieve the previously exported data, matching whichever `backup_egress_mode`
   was used to export it:
   - **`media`**: physically copy the exported data back into
     `/opt/backup-export` on the bastion (same default path, now used as the restore
     workspace).
   - **`internal`**: handled automatically by step 3 below (pulls from the same
     internal target).
   - **`network`/`both`**: first, on the staging host:
     ```bash
     cd staging/playbooks
     ansible-playbook retrieve-backup.yaml -i ../inventory/inventory.yaml
     ```
     then physically copy (or rsync) the resulting bundle to the bastion.
3. On the bastion, pull the data in and upload it into the new cluster's NooBaa:
   ```bash
   ansible-playbook restore-from-export.yaml
   ```
   This waits until Velero's `BackupStorageLocation` picks up the restored backup
   metadata, then prints the discovered `Backup` name(s).
4. Finish with the normal restore step (§4), using the backup name printed above:
   ```bash
   ansible-playbook trigger-restore.yaml -e trigger_oadp_restore_backup_name=<backup-name>
   ```

See [`roles/ocp/configure_mcg_backup_export`](../bastion/roles/ocp/configure_mcg_backup_export/README.md)
for the full design of this reverse relay.

## 6. Restoring a CNPG-managed namespace

A namespace running CloudNativePG-managed Postgres is backed up and restored through
the same steps 1–5 above as any other stateful namespace — full objects and PV data,
one Schedule, one restore flow. It needs one extra flag on restore:
`trigger_oadp_restore_cnpg_namespaces`, so the cluster-scoped RBAC and Lease CNPG
depends on get recreated in the restored namespace:

```bash
ansible-playbook trigger-restore.yaml \
  -e trigger_oadp_restore_backup_name=<backup-name> \
  -e '{"trigger_oadp_restore_namespace_mapping": {
        "<cnpg-namespace-1>": "<cnpg-namespace-1>-restore",
        "<cnpg-namespace-2>": "<cnpg-namespace-2>-restore"
      }}' \
  -e '{"trigger_oadp_restore_cnpg_namespaces": ["<cnpg-namespace-1>", "<cnpg-namespace-2>"]}'
```

This recreates the `ClusterRoleBinding`s scoped to each restored namespace's
ServiceAccount, and deletes each restored `Lease` so CNPG recreates it fresh — both
needed because `includeClusterResources: false` never backs up cluster-scoped
objects, and a restored Lease still carries the original cluster's owner reference.
Confirmed against a live rehearsal (2026-12-04). See
[`roles/ocp/trigger_oadp_restore`](../bastion/roles/ocp/trigger_oadp_restore/README.md)'s
"CNPG post-restore fixups" section for exactly what runs and its one remaining
unverified assumption (`cnpg-manager`/`cnpg-scc-role` as shared ClusterRoles across
every CNPG-managed namespace) — not yet confirmed against more than one CNPG
database.

Confirm each namespace's `Cluster` reconciles and data is intact — this role only
confirms the ClusterRoleBinding/Lease objects were (re)created, not application
health:
```bash
for ns in <cnpg-namespace-1> <cnpg-namespace-2>; do
  oc get cluster -n "${ns}-restore"
  oc get pods -n "${ns}-restore"
done
```

## 7. Restoring namespaces with OBC buckets

An app that gets its S3 bucket from a NooBaa `ObjectBucketClaim` (OBC) needs extra
handling. OADP backs up the OBC object and the Secret/ConfigMap holding the bucket's
credentials, but **not the bucket's contents, and not the NooBaa bucket or account
behind it**. After a restore, the OBC points at a binding that no longer exists, so
it stays `Pending`. The restored Secret holds the old keys, so the app fails with an
invalid-access-key error. Creating the bucket by hand doesn't fix it: the OBC binds
to it, but the bucket belongs to a different NooBaa account, so the OBC's keys still
can't use it.

The bucket's contents can only come from the export (§3), so list each app OBC once
in `staging/inventory/inventory.yaml`:

```yaml
backup_app_obcs:
  - {namespace: <app-namespace>, name: <obc-name>}
```

- **Export** (`export-backup.yaml`): each OBC's bucket is exported to
  `/opt/backup-export/_obc/<namespace>/<obc-name>`, found through the OBC's
  ConfigMap, so a generated bucket name doesn't matter. Don't also list these
  buckets in `backup_export_buckets`. Buckets listed there are re-created on import
  (§5) as admin-owned buckets, which an OBC can't use.
- **Restore** (`trigger-restore.yaml`): after Velero finishes, each listed OBC that
  isn't `Bound` is deleted along with its stale Secret, ConfigMap and ObjectBucket.
  It's then re-created with the same storage class and bucket settings, so NooBaa
  issues a new bucket, account and keys. The role waits for `Bound` and reloads the
  exported data into the new bucket. Last, it restarts the namespace's Deployments
  and StatefulSets so they pick up the new credentials.

```bash
ansible-playbook trigger-restore.yaml -e trigger_oadp_restore_backup_name=<backup-name>
```

Before it changes anything, the role stops if:
- an OBC's exported data is missing from the bastion. Set
  `trigger_oadp_restore_obc_require_data: false` to accept an empty bucket instead.
- a bucket with the OBC's name already exists in NooBaa, e.g. one created by hand.
  Set `trigger_oadp_restore_obc_replace_existing_bucket: true` to delete it and
  reload it from the export.

OBCs that are already `Bound` are never touched. In a rehearsal with
`trigger_oadp_restore_namespace_mapping`, the re-created OBC gets a generated bucket
name, so it can't collide with the live namespace's bucket. In a restore into the
original namespace, it keeps its original bucket name. See
[`roles/ocp/trigger_oadp_restore`](../bastion/roles/ocp/trigger_oadp_restore/README.md)'s
"ObjectBucketClaim post-restore fixups" for the details and what is still
unverified.

## Known limitations

- No automated post-restore application health check — only Velero's reported phase
  is verified; confirm the application works after any restore.
- DR scope is single-site: there is no secondary site, cross-site replication, or
  automated failover. Recovery from total node loss is reinstall + restore (§5), not
  failover.
- Log/metrics data (Loki/Tempo) is not included in the external export path — only
  application object-storage data and Velero backups are.
