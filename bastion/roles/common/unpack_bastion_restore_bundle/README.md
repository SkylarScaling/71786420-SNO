# unpack_bastion_restore_bundle

## tl;dr

Reverse of `package_staging_bundle` — extracts the restore bundle staging's
`package_bastion_restore_bundle` produced, once physically copied (or rsynced) back
to the bastion. Only needed for `backup_egress_mode: network`/`both`.

### To use this correctly:

- Run via `bastion/playbooks/restore-from-export.yaml` — gated there on
  `backup_egress_mode in ['network', 'both']`.
- Fails fast with a pointer back to the staging-side role if
  `bastion_restore_bundle_path` (default `~/sno-bastion-restore-bundle.tar.gz`)
  isn't present yet.
- Extracts into `backup_restore_workspace` (same default path as
  `export_backup_from_noobaa`'s `backup_export_workspace`) — `import_backup_to_noobaa`
  reads from there next.

## Full Details:

`package_bastion_restore_bundle` (staging) already flattens the bundle to put bucket
data directly at its root before archiving — see that role's README for why (the
forward `package_staging_bundle`/`unpack_staging_backup_bundle` pair leaves an extra
directory-name nesting level that this role's counterpart deliberately strips out on
the way back, rather than guessing at that nesting here). So this role extracts the
bundle as-is, no `--strip-components` needed.
