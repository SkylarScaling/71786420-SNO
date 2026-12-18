# trigger_oadp_restore

## tl;dr

Triggers a Velero `Restore` from a named `Backup` — closes the "DR restore rehearsal
is not automated" gap `configure_oadp_backup`'s README flags.

### To use this correctly:

- Must be given a backup to restore from — there's no default. List available
  backups first: `oc get backups -n openshift-adp --kubeconfig <path>`. Then run:
  ```
  ansible-playbook trigger-restore.yaml -e trigger_oadp_restore_backup_name=<name>
  ```
- **For a DR rehearsal against a still-live cluster, set
  `trigger_oadp_restore_namespace_mapping`** (e.g.
  `{app-team: app-team-restore-test}`) so the restore lands in a renamed namespace
  instead of overwriting the live one. Leave it empty (default) only when you
  actually intend to restore into the original namespace(s) — e.g. after real data
  loss, not for a rehearsal.
- Waits for the `Restore` to reach `Completed` and fails (with a pointer to
  `oc describe restore`/Velero's own logs) if it doesn't.
- **This role only confirms Velero's own reported phase** — it does not verify the
  application actually comes back healthy with the restored data. Check that
  yourself after the restore completes.
- **Restoring a namespace that runs CNPG-managed Postgres?** Also set
  `trigger_oadp_restore_cnpg_namespaces` to that namespace's name(s) (the *source*
  names, same keys used in `trigger_oadp_restore_namespace_mapping`) — see "CNPG
  post-restore fixups" below.
- **Restoring a namespace whose app uses an `ObjectBucketClaim` bucket?** List the
  claim in `backup_app_obcs` in the inventory, and pull the latest export onto the
  bastion first. This role re-provisions the claim and reloads its data. See
  "ObjectBucketClaim post-restore fixups" below.

## Full Details:

## `restorePVs`

Defaults to `true` — restores kopia-uploaded PV snapshot data, not just Kubernetes
object metadata. Set `trigger_oadp_restore_restore_pvs: false` if you only want the
Kubernetes resources restored (rare — most DR scenarios need the actual data back).

## CNPG post-restore fixups

A CNPG-managed namespace is backed up in full, same as any other stateful namespace
(`configure_oadp_backup`'s "CNPG-managed Postgres") — but restoring it still hits two
gotchas beyond a normal restore, confirmed against a live rehearsal (2026-12-04):
missing cluster-scoped RBAC (`includeClusterResources: false` never backs up
`ClusterRoleBinding`s), and a stale restored `Lease` blocking CNPG's reconciliation in
the renamed namespace. Setting `trigger_oadp_restore_cnpg_namespaces` to the list of
CNPG *source* namespaces being restored makes this role handle both automatically:

1. Recreates the `ClusterRoleBinding`s listed in `trigger_oadp_restore_cnpg_clusterroles`
   (default `cnpg-manager`, `cnpg-scc-role`), scoped to each restored namespace's
   `trigger_oadp_restore_cnpg_serviceaccount` (default `cnpg-manager`).
2. Deletes the restored `Lease` (named after each namespace's CNPG `Cluster` resource)
   so CNPG recreates it fresh — safe and idempotent even if it wasn't actually stale.

**Not yet confirmed against more than one CNPG-managed namespace**: the
`ClusterRoleBinding` recreation assumes `cnpg-manager`/`cnpg-scc-role` are shared
ClusterRoles across every CNPG-managed namespace under one CNPG operator instance,
with only the ServiceAccount's own namespace differing per binding. Verify this holds
(`oc get clusterrolebinding -o yaml | grep -B5 cnpg` against a live, non-restored
namespace) before relying on this across multiple CNPG databases — flag any mismatch
found so `trigger_oadp_restore_cnpg_clusterroles`/`_serviceaccount` can be made
per-namespace instead of global if that turns out to be necessary.

This role still only confirms the `ClusterRoleBinding`/`Lease` objects were
(re)created, the same way it only confirms Velero's own reported phase for the
restore itself — verify each CNPG `Cluster` actually reconciles and the application
data is intact yourself.

## ObjectBucketClaim post-restore fixups

Velero restores an OBC's object, Secret and ConfigMap. It doesn't restore the NooBaa
bucket, the per-claim NooBaa account, or the cluster-scoped `ObjectBucket`, because
`includeClusterResources: false` and NooBaa state isn't a Kubernetes object. It
doesn't restore the bucket's contents either. The restored claim keeps a stale
`spec.objectBucketName` and stays `Pending`. Its Secret holds keys for an account
that no longer exists, so the app gets "invalid access key". Creating the bucket by
hand doesn't help. The claim binds to it, but the bucket is owned by whichever
account created it, so the claim's keys can't use it. (Seen on a customer rehearsal,
2026-12-17.)

For each entry in `trigger_oadp_restore_obcs` (default: `backup_app_obcs`, source
namespaces, the same list `export_backup_from_noobaa` exports), `tasks/obc_fixups.yml`
does the following once the `Restore` completes:

1. Skips claims that aren't in the restored namespace, and claims that are already
   `Bound`. A live claim is never touched.
2. Before changing anything, it fails if the exported data at
   `trigger_oadp_restore_obc_data_dir/<namespace>/<name>` is missing (unless
   `trigger_oadp_restore_obc_require_data: false`). It also fails if a bucket with
   the claim's name already exists in NooBaa (unless
   `trigger_oadp_restore_obc_replace_existing_bucket: true`, which deletes and
   reloads it, and only when exported data exists).
3. Clears the claim's finalizers. Deletes the claim, its Secret and ConfigMap, and
   any `ObjectBucket` whose `claimRef` points at it in the destination namespace.
4. Re-creates the claim with only `storageClassName`, `additionalConfig` and the
   claim's labels, minus the provisioner's own label. Restoring into the original
   namespace keeps `bucketName`. Restoring into a mapped namespace uses
   `generateBucketName`, so it can't collide with the live bucket.
5. Waits for `Bound` (`trigger_oadp_restore_obc_bound_retries`/`_delay`), reads the
   new `BUCKET_NAME`, and `rclone sync`s the exported data into it using the NooBaa
   admin credentials (`{{ bin_dir }}/rclone`, same as the export/import roles).
6. Restarts every Deployment and StatefulSet in each affected namespace, so they
   pick up the new Secret/ConfigMap (`trigger_oadp_restore_obc_restart_workloads`).

**Not yet verified against a live cluster:**
- that NooBaa provisions the re-created claim cleanly once the stale objects are
  gone;
- that the admin account can write to and purge a bucket owned by a claim's account;
- that `bucket-provisioner` is the only provisioner-managed label to strip.

Confirm all three on the first rehearsal. Also check that the app reads its bucket
name from the claim's ConfigMap rather than hard-coding it, because a mapped
restore gets a new generated name.

## Why a separate role from `trigger_oadp_backup`

Different Velero CR (`Restore` vs `Backup`), different required input (an existing
backup name, not a scope), and a different safety concern (accidentally overwriting
live data via `namespaceMapping`) — kept separate rather than one role branching on
an `action: backup|restore` var.
