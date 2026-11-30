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

## Full Details:

## `restorePVs`

Defaults to `true` — restores kopia-uploaded PV snapshot data, not just Kubernetes
object metadata. Set `trigger_oadp_restore_restore_pvs: false` if you only want the
Kubernetes resources restored (rare — most DR scenarios need the actual data back).

## Why a separate role from `trigger_oadp_backup`

Different Velero CR (`Restore` vs `Backup`), different required input (an existing
backup name, not a scope), and a different safety concern (accidentally overwriting
live data via `namespaceMapping`) — kept separate rather than one role branching on
an `action: backup|restore` var.
