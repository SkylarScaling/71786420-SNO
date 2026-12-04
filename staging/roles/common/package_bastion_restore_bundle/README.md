# package_bastion_restore_bundle

## tl;dr

Reverse of `package_staging_bundle` — packages the backup data
`pull_backup_from_external_target` just retrieved for the trip back to the bastion
(physically carried or rsynced, same `bastion_transfer_*` vars
`package_bastion_bundle` already established). Only needed for
`backup_egress_mode: network`/`both`.

### To use this correctly:

- Run as the second half of `staging/playbooks/retrieve-backup.yaml`, right after
  `pull_backup_from_external_target`.
- `bastion_transfer_method: media` (default) just produces the tar.gz and prints
  instructions; `rsync` also pushes it straight to the bastion — same two-mode
  pattern `package_bastion_bundle`/`package_staging_bundle` already use.

## Full Details:

## Why this role strips a directory-name nesting level before archiving

`package_staging_bundle` archives `backup_export_workspace` itself (not its
contents), so the data that actually lands on the external target sits one level
deep under that directory's basename (e.g. `backup-export/<bucket>/...`), not
directly at the target's root. Rather than hardcoding that basename here — fragile
if `backup_export_workspace` is ever overridden — this role finds the single
top-level directory `pull_backup_from_external_target` just pulled down and archives
*its* contents (trailing slash on the `archive` module's `path:`, which omits the
directory name itself from the resulting tar). That keeps the bundle this role
produces flat, so `unpack_bastion_restore_bundle` on the bastion side can extract it
directly into `backup_restore_workspace` with no `--strip-components` guessing.
Fails fast if more than one top-level directory is found — a sign
`pull_backup_from_external_target` didn't retrieve what was expected.
