# import_backup_to_noobaa

## tl;dr

Reverse of `export_backup_from_noobaa` — uploads previously-exported bucket data back
into a freshly re-provisioned cluster's NooBaa instance, so Velero's own
`BackupStorageLocation` sync discovers it as a restorable `Backup` CR again.

### To use this correctly:

- Run as the last step of `bastion/playbooks/restore-from-export.yaml` — not meant
  to run standalone, since it needs `backup_restore_workspace` already populated by
  whichever pull role matches the environment's `backup_egress_mode`.
- Fails fast, per bucket, with a pointer to the right pull role/manual step, if the
  expected data isn't present in `backup_restore_workspace`.
- Finishes by waiting for Velero to list at least one `Backup` CR, then prints what's
  available — follow up with
  `bastion/playbooks/trigger-restore.yaml -e trigger_oadp_restore_backup_name=<name>`.

## Full Details:

## Why wait for Velero, not just finish after the upload

Velero doesn't restore from raw bucket contents directly — it discovers backups by
periodically syncing its `BackupStorageLocation` and creating matching `Backup` CRs
for whatever backup metadata it finds. Uploading the data alone leaves nothing
visible to `trigger_oadp_restore` until that sync happens; this role waits for it
(`backup_restore_sync_retries`/`_delay`) so the playbook doesn't end with an
operator believing the restore path is ready when Velero hasn't caught up yet.

## Bucket naming

`backup_restore_buckets` defaults to `backup_export_buckets` (the same list that was
exported) — this only works unmodified if the re-provisioned cluster's
`configure_oadp_backup` produced the same `backup_s3_bucket` name, which it will as
long as `cluster_name` is unchanged across the re-provision. Override
`backup_restore_buckets` if restoring into a differently-named bucket.

## App ObjectBucketClaim buckets aren't imported here

Buckets this role uploads are created by the NooBaa admin account. An app
`ObjectBucketClaim` that later binds to one of them by name can't access it with its
own credentials, which shows up as an invalid-access-key error in the app. So app
OBC buckets are left out of this role. List them in `backup_app_obcs` instead, and
`trigger_oadp_restore` reloads their data after it re-provisions each claim. If
`backup_restore_buckets` contains anything other than `backup_s3_bucket`, this role
prints a warning. See `docs/backup-and-recovery.md` §7.

## Out of scope: CNPG-managed Postgres data

This only restores NooBaa bucket data OADP/Velero itself wrote (and any other
exported application buckets) — it has nothing to do with CloudNativePG's own Barman
Cloud backups. See `configure_oadp_backup`'s README, "CNPG-managed Postgres", for why
that data needs CNPG's own restore mechanism instead.
