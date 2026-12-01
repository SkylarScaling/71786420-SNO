# pull_backup_from_internal_target

## tl;dr

Reverse of `push_backup_to_internal_target` — pulls previously-exported backup data
back from the customer's on-prem backup target into the bastion workspace, for
restoring into a freshly re-provisioned cluster's NooBaa instance after total node
loss.

### To use this correctly:

- Run via `bastion/playbooks/restore-from-export.yaml`, not directly — it's gated
  there on `backup_egress_mode == 'internal'`.
- Uses the same `backup_internal_target_*` vars `push_backup_to_internal_target`
  does — nothing new to configure if that role is already set up.
- Pulls into `backup_restore_workspace` (same default path as
  `export_backup_from_noobaa`'s `backup_export_workspace`) — `import_backup_to_noobaa`
  reads from there next.

## Full Details:

Same per-target-type (`s3`/`smb`/`sftp`/`local`) rclone remote-spec resolution as
`push_backup_to_internal_target`, just used as the sync source instead of the
destination. See that role's README for the full per-type variable list.
