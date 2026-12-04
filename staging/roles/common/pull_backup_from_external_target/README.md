# pull_backup_from_external_target

## tl;dr

Reverse of `push_backup_to_external_target` — pulls previously-exported backup data
back down from the real external target, staging it on staging for
`package_bastion_restore_bundle` to relay back to the bastion. Only needed for
`backup_egress_mode: network`/`both`.

### To use this correctly:

- Run via `staging/playbooks/retrieve-backup.yaml`, followed by
  `package_bastion_restore_bundle` — the two always run together.
- Uses the same `backup_external_target_*` vars `push_backup_to_external_target`
  does — nothing new to configure if that role is already set up.
- Downloads `rclone` directly here if missing (staging has real internet) — same as
  `push_backup_to_external_target`, deliberately not routed through the
  staging→bastion mirroring pipeline the way bastion-side tools are.

## Full Details:

Same per-target-type (`s3`/`smb`/`sftp`/`local`) rclone remote-spec resolution as
`push_backup_to_external_target`, just used as the sync source instead of the
destination. See that role's README for the full per-type variable list.
