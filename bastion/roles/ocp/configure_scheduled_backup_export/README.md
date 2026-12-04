# configure_scheduled_backup_export

## tl;dr

Runs `bastion/playbooks/export-backup.yaml` automatically on a schedule, instead of
requiring a human to trigger it. A `CronJob` inside the cluster SSHes back out to the
bastion host and invokes the existing playbook there.

### To use this correctly:

- Set `scheduled_backup_export_bastion_host`/`_bastion_user` (the bastion's own
  address/SSH user, reachable from the SNO node's network) in
  `staging/inventory/inventory.yaml` — this role fails fast if either is unset.
- Only `scheduled_backup_export_egress_mode: media` or `internal` are accepted —
  `network`/`both` need the staging hop and must stay a manual, on-demand run. See
  "Why not `network`/`both`" below.
- Generate a **dedicated** keypair for this role
  (`ssh-keygen -t ed25519 -f ~/.ssh/scheduled-backup-export_ed25519 -N ''`, matching
  `scheduled_backup_export_ssh_private_key`'s default path) and add the public half
  to the bastion user's `~/.ssh/authorized_keys` — see "Restricting the SSH key"
  below before doing this with a full-shell key.
- Set `scheduled_backup_export_enabled: false` to suspend the CronJob without
  removing it (goes back to purely manual exports).

## Full Details:

## Why not `network`/`both`

The cluster has no internet route on either provider — `network`/`both` relay staged
backup data through the staging host, the only one with real internet
(`staging/roles/common/push_backup_to_external_target`). That hop already requires a
human-initiated physical/SSH transfer from the bastion to staging; automating it from
inside the cluster would mean giving an in-cluster workload a credential chain that
eventually reaches the public internet, which this repo's fully-disconnected design
deliberately avoids. `media` (data staged on the bastion for manual removable-media
handoff) and `internal` (pushed straight to an on-prem target on the same
disconnected network) both complete entirely within the bastion/SNO private network,
so only those two are safe to automate here.

## Restricting the SSH key

Giving a cluster workload SSH access to the bastion host is a real trust-boundary
expansion — nothing in this repo previously let a cluster-side component reach
outside the cluster's own network boundary at all. At minimum, use a dedicated
keypair (not the `ssh_private_key`/relay-key pair already used for the
bastion→staging hop) so a compromised Secret can't be used for anything beyond this
one capability. Stronger: restrict the key in the bastion's `authorized_keys` with a
forced command, e.g.:

```
command="cd {{ bastion_bundle_dir }}/bastion/playbooks && ansible-playbook export-backup.yaml -e backup_egress_mode=internal",no-port-forwarding,no-X11-forwarding,no-agent-forwarding ssh-ed25519 AAAA...
```

so the key can only ever run that one playbook with that one egress mode, regardless
of what command the CronJob actually sends.

## What it does

1. Fails fast if `scheduled_backup_export_egress_mode` isn't `media`/`internal`, or if
   the bastion host/user vars aren't set.
2. Creates a `Secret` (`scheduled-backup-export-ssh-key`, in
   `scheduled_backup_export_namespace`, default `openshift-adp`) holding the private
   key from `scheduled_backup_export_ssh_private_key`.
3. Creates a `CronJob` (`scheduled_backup_export_schedule`, default `30 3 * * *` — a
   30-minute offset after `configure_oadp_backup`'s own `oadp_backup_schedule_cron`
   default, so the Velero backup being exported has finished first) running
   `scheduled_backup_export_ssh_image` (a mirrored `support-tools` image, which ships
   an ssh client — see `stage_mirror_content`'s `oc_mirror_additional_images`;
   confirmed live that `rhel9/openssh-client` doesn't exist as its own image), which
   SSHes to the bastion
   and runs `export-backup.yaml -e backup_egress_mode={{ scheduled_backup_export_egress_mode }}`.

`suspend: {{ not scheduled_backup_export_enabled }}` keeps the CronJob object present
but idle when disabled, rather than deleting/recreating it.
