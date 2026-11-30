# trigger_oadp_backup

## tl;dr

Triggers a one-off Velero `Backup` immediately, instead of waiting for
`configure_oadp_backup`'s daily `Schedule` to fire — useful before testing the
export relay (`bastion/playbooks/export-backup.yaml`) so there's actually something
in `backup_s3_bucket` to export.

### To use this correctly:

- Run `bastion/playbooks/trigger-backup.yaml`. It applies, then waits for, a `Backup`
  CR named `manual-backup-<timestamp>` and fails if it doesn't reach `Completed`.
- Uses the same `oadp_backup_scope`/`oadp_backup_stateful_namespaces`/
  `oadp_backup_excluded_namespaces`/`oadp_backup_ttl` vars `configure_oadp_backup`'s
  `Schedule` uses — set those the same way, in `staging/inventory/inventory.yaml`.
- If `oadp_backup_scope: stateful` and `oadp_backup_stateful_namespaces` is empty,
  this prints a warning but still runs — see "Known gotcha" below before relying on
  the result.
- Requires `configure_oadp_backup` (and therefore `configure_mcg`) to already be
  installed — this role doesn't install OADP itself, only creates a `Backup` CR
  against an existing `DataProtectionApplication`.

## Full Details:

## Known gotcha: empty `includedNamespaces` means "all namespaces," not "none"

Velero treats an empty/unset `includedNamespaces` list as "no filter" — i.e. every
namespace — not "nothing." `oadp_backup_stateful_namespaces` defaults to `[]` (this
repo doesn't deploy the application team's RabbitMQ/Postgres/Keycloak stack itself,
so it doesn't know their namespace(s) until told). Until that's set per-environment,
`oadp_backup_scope: stateful`'s intended "only these namespaces" behavior silently
becomes "every namespace's resources" (still `includeClusterResources: false`, so
cluster-scoped resources are still excluded). Confirmed live during initial backup
export testing. Set `oadp_backup_stateful_namespaces` once the app team's real
namespace(s) are known to get the intended scoped behavior.

## Why a separate role from `configure_oadp_backup`

`configure_oadp_backup` installs OADP once, as part of initial cluster setup — its
`Schedule` CR is meant to run unattended indefinitely. This role is for on-demand use
(testing, or forcing a backup ahead of a risky change) without touching that
`Schedule`, so it's its own playbook (`trigger-backup.yaml`), not folded into
`configure-backup-dr.yaml`.
