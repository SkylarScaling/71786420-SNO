# SNO Bare-Metal Production Automation

Ansible automation that builds, configures, and maintains a Single Node OpenShift
(SNO) platform on a single bare-metal server (single server, single switch, single
bastion), as a repeatable, disconnected deployment.

The platform runs **fully disconnected (air-gapped)** — the SNO node and its bastion
have no internet route at all, and are not assumed to have a live network path to the
staging host either. This automation is split into two fully independent top-level
trees for that reason:

- **`staging/`** — runs directly on the internet-connected staging host (`hosts:
  localhost`). Mirrors release/operator content and the install-time binaries to
  disk, then packages everything the bastion needs — content, binaries, the entire
  `bastion/` tree, and resolved per-environment config — into one uncompressed `tar`.
- **`bastion/`** — runs directly on the bastion (`hosts: localhost`), once that
  tar has been physically copied there (the default) or rsynced over (opt-in —
  see `staging/roles/common/package_bastion_bundle`'s README). Installs the mirror
  registry, generates and boots the agent-based install ISO, and configures every
  Day 2 feature (storage, logging, tracing, alerting, backup/DR) against the live
  cluster.

See `docs/architectural-decisions.md` #2 for the full disconnected-mirroring
rationale.

## Architecture design documents

[`docs/bare-metal-architecture.md`](docs/bare-metal-architecture.md) is the full
implementation reference — what's deployed, why, which role/playbook owns it, and a
requirements-traceability table back to the customer's stated requirements. It's a
living document: update it alongside any role/playbook change, and treat it (not
memory of what was built) as the source of truth for what this repo currently does.

[`docs/architectural-decisions.md`](docs/architectural-decisions.md) covers the
narrower *why* behind specific carried-forward design patterns (disconnected content
mirroring, OADP backup/DR storage isolation).

[`docs/backup-and-recovery.md`](docs/backup-and-recovery.md) is the operational
runbook for backup, export, and restore — concrete commands, not design rationale.

[`docs/cluster-upgrades.md`](docs/cluster-upgrades.md) is the operational runbook for
OCP version and operator upgrades — same concrete-commands style as the backup
runbook.

[`docs/openshift-ai-test-runbook.md`](docs/openshift-ai-test-runbook.md) is a manual
procedure for test-installing OpenShift AI using Red Hat's disconnected helper image
list — not an automated feature of this repo.

## Status

Implemented using the Agent-Based Installer pattern against the target production
hardware (Dell PowerEdge R7725, iDRAC9/10). ISO generation and BMC virtual-media boot
(standard Redfish via `community.general.redfish_command`) are both implemented;
**still unverified against real hardware** (no live BMC tested against yet) and will
fail fast with a clear message until `bmc_address`/`bmc_username`/`bmc_password`/
`iso_http_url` are set per-environment in `staging/inventory/inventory.yaml`. The
staging/bastion bundle handoff itself is also unverified against a real two-host
transfer — see the known gaps called out in `package_bastion_bundle`'s and
`unpack_bastion_bundle`'s READMEs.

## Repository structure

```
staging/
  inventory/inventory.yaml      # THE single source of per-environment config (BMC/network/customer-specific vars) — edit here only
  playbooks/
    stage-and-package.yaml      # stage_mirror_content + package_bastion_bundle
    sync-bastion-rpms.yaml      # sync_bastion_rpms + package_bastion_rpms_bundle, standalone
    full-staging-setup.yaml     # imports stage-and-package.yaml
    receive-backup.yaml         # unpack_staging_backup_bundle + push_backup_to_external_target
    retrieve-backup.yaml        # pull_backup_from_external_target + package_bastion_restore_bundle (reverse of receive-backup.yaml, for restore after total node loss)
    group_vars/all.yaml         # generic, non-secret defaults only
  roles/common/
    stage_mirror_content        # mirror release/operator content + binaries to disk
    sync_bastion_rpms           # mirror the bastion's own OS RPMs (reposync/resolve), run standalone or from stage_mirror_content
    stage_app_content           # run the customer's scripts to pull app images/manifests/helm charts from Harbor, tar them for the bundle
    package_bastion_bundle      # archive content + binaries + bastion/ tree + resolved config into one tar
    package_bastion_rpms_bundle # archive sync_bastion_rpms's output into its own, separately-shipped tar.gz
    push_backup_to_external_target  # backup-export relay, final hop
    unpack_staging_backup_bundle  # backup-export relay, receives the bastion's bundle
    pull_backup_from_external_target   # restore-from-export relay, reverse of push_backup_to_external_target
    package_bastion_restore_bundle     # restore-from-export relay, reverse of unpack_staging_backup_bundle
bastion/
  inventory/inventory.yaml      # minimal placeholder — localhost only
  playbooks/
    provision-sno.yaml          # unpack bundle -> prepare bastion -> mirror registry -> install-config -> agent ISO -> BMC boot -> wait for install -> configure mirror CatalogSources -> cluster health check
    unpack-bastion-rpms.yaml    # unpack_bastion_rpms_bundle, standalone
    destroy-sno.yaml
    configure-storage.yaml / configure-metallb.yaml / configure-logging.yaml /
    configure-tracing.yaml / configure-alerting.yaml / configure-backup-dr.yaml
    push-app-images.yaml        # run the customer's scripts to push the staged app images into the on-cluster Quay
    mirror-refresh.yaml         # standalone content refresh + on-cluster app Quay
    prune-mirror-registry.yaml  # delete superseded releases/operators from the bastion mirror registry (dry run with space estimate unless confirmed)
    export-backup.yaml          # periodic/on-demand app-S3-data egress out of the bastion
    restore-from-export.yaml    # reverse of export-backup.yaml, for restore after total node loss
    trigger-backup.yaml         # force an ad-hoc Velero backup now, instead of waiting for the daily Schedule
    trigger-restore.yaml        # restore from a named Velero backup (DR rehearsal or real recovery)
    upgrade-sno.yaml / simulate-node-failure.yaml
    full-bastion-setup.yaml     # provision + storage + MetalLB + logging + tracing + alerting + backup
    group_vars/all.yaml         # placeholder — overwritten by unpack_bastion_bundle from staging's resolved config
  roles/
    common/    # bundle unpack/package (main + separate RPMs bundle), mirror registry install, install-config rendering, kubeconfig wait, bastion services, backup export/restore, cluster health check, stepping operators through upgrade channels
    baremetal/ # bastion prep, agent ISO generation, BMC boot
    ocp/       # Day 2 features: mirror CatalogSources, LVMS/MCG, OADP, logging, tracing, alerting, custom alert rules, storage dashboard, MetalLB, upgrades, Quay
docs/          # architecture reference (provider-agnostic, customer-facing)
```

## Quick start

1. Fill in `staging/inventory/inventory.yaml` with the real BMC credentials, MAC
   address, rendezvous IP, DNS/gateway/NTP, storage device paths, SMTP, and
   backup-export vars it already has placeholders for. This is the **one** file to
   edit — everything the bastion needs is derived from it.

2. On the staging host, stage content and package the bastion bundle:

   ```bash
   cd staging/playbooks
   ansible-playbook full-staging-setup.yaml -i ../inventory/inventory.yaml
   ```

   This produces `<staging_root_dir>/export/sno-bastion-bundle-<cluster_name>.tar` by
   default (`/opt/staging/export/`, physical-media transfer) — copy it to the bastion and extract it into an
   empty working directory there (e.g. `~/sno-deploy/`). To push it over the network
   instead, set `bastion_transfer_method: rsync` (and the matching
   `bastion_transfer_*` vars) in `staging/inventory/inventory.yaml` — see
   `staging/roles/common/package_bastion_bundle`'s README.

3. On the bastion, from inside the extracted bundle's `bastion/playbooks` directory,
   run the full production rollout:

   ```bash
   cd bastion/playbooks
   ansible-playbook full-bastion-setup.yaml -i ../inventory/inventory.yaml
   ```

   Or step by step:

   ```bash
   ansible-playbook provision-sno.yaml        -i ../inventory/inventory.yaml
   ansible-playbook configure-storage.yaml    -i ../inventory/inventory.yaml
   ansible-playbook configure-metallb.yaml    -i ../inventory/inventory.yaml
   ansible-playbook configure-logging.yaml    -i ../inventory/inventory.yaml
   ansible-playbook configure-tracing.yaml    -i ../inventory/inventory.yaml
   ansible-playbook configure-alerting.yaml   -i ../inventory/inventory.yaml
   ansible-playbook configure-backup-dr.yaml  -i ../inventory/inventory.yaml
   ```

4. Tear down (destructive — see the role's own guard):

   ```bash
   ansible-playbook destroy-sno.yaml -i ../inventory/inventory.yaml
   ```

See `staging/README.md` and `bastion/README.md` for the full variable reference on
each side.
