# Bare-Metal Production Architecture

**Status: living document — maintain alongside the automation.** Whenever a role,
playbook, or variable referenced here changes, update this doc in the same change.
When they drift, treat this doc as wrong until reconciled, not the automation —
verify against the actual `roles/`/`playbooks/` tree before trusting a stale
description here.

This is the implementation reference for the **bare-metal production** Single Node
OpenShift (SNO) platform this repo builds — what's deployed, why, and which
role/playbook owns it. It's written to be shared with the customer as well as used
internally — parameters are described generically (as the variables this repo
already uses), with real per-environment values (IPs, hostnames, credentials) living
only in `staging/inventory/inventory.yaml`, never in this document, so the
automation stays reusable across environments/deployments.

This document describes the bare-metal production target only, and can be lifted
out of this repo on its own (alongside `architectural-decisions.md`) as the
standalone design reference for the customer deployment.

See [`architectural-decisions.md`](architectural-decisions.md) for the *why* behind
specific carried-forward design patterns (disconnected mirroring, backup storage
isolation). This document is the current-state *what or where*: the full system as
built, and a traceability table back to the customer's stated requirements.

## Prerequisites (outside this automation)

Nothing in this list is provisioned or validated by this repo — these are inputs
the automation assumes already exist, either supplied by the customer or prepared by
the operator running it, before any playbook is run. Several roles fail fast (loudly,
not silently) when one of these is missing, but only once a playbook actually reaches
that point — confirm the list below up front rather than discovering gaps one failed
task at a time.

**From the customer:**

| Item | Detail |
|---|---|
| Physical hardware racked, cabled, powered | Dell PowerEdge R7725, single switch (dual switch opt-in) — §10 |
| Staging host and bastion both provisioned as RHEL 10, with `rhel-10-for-x86_64-baseos-rpms`/`-appstream-rpms` attached to staging's subscription | Must match exactly — `sync_bastion_rpms` resolves/downloads RPMs on staging for an offline `dnf install` on the bastion (`bastion_packages`/`bastion_required_repos`); a version mismatch installs cleanly on neither host or silently resolves the wrong RPM set — §3 |
| iDRAC9/10 reachable from the bastion's network, with BMC credentials | `bmc_address`/`bmc_username`/`bmc_password` — §10 |
| Static IP/gateway/MAC assignments for the SNO node (and the bastion itself) | `rendezvous_ip`, `sno_mac_address`, `default_gateway`, `machine_network_cidr` — this repo consumes these, it doesn't assign them |
| The SNO node's real hostname, primary NIC device name, and target install disk | `sno_hostname`/`sno_interface_name`/`sno_root_device` — role defaults are generic placeholders (`sno-master-0`/`eno1`/unset); confirmed live as a real mismatch when left at those defaults instead of the actual hardware's values. `sno_root_device` is required for any bare-metal deployment, not just multi-disk hardware — it also pins `baremetal_destroy_sno`'s wipe target, where there's no safe default to guess — §10 |
| DNS records created against `base_domain` | `mirror.<base_domain>`, `api.`/`api-int.`/`*.apps.<cluster_name>.<base_domain>`, plus app-specific hostnames — full list and purpose in §9 |
| NTP server reachable from the SNO node/bastion network | `ntp_server` — §9 |
| SMTP relay reachable from the cluster network | `alert_smtp_host`/`alert_email_to` — `configure_alerting` assumes direct reachability, it doesn't stand up a relay |
| MetalLB address pool: a contiguous, routable, reserved IP range on the machine network | `metallb_address_pool` — §5; non-HTTP TCP middleware only |
| External backup target (S3, SMB, SFTP, or already-mounted local path), only if `backup_egress_mode: network` or `both` | `backup_external_target_type` + per-type vars — §8 |
| Outbound firewall egress from the staging host to Red Hat's content sources | `registry.redhat.io`, `quay.io`, `mirror.openshift.com`, `console.redhat.com` and friends — §3; the bastion and SNO node need no egress at all |
| A way to physically carry the bastion bundle from staging to the bastion | Removable media by default (`bastion_transfer_method: media`); a network path between the two hosts only if `rsync` is opted into instead — §2 |

**From the operator running this automation (prepared once per environment, before
`staging/inventory/inventory.yaml` is filled in):**

| Item | Detail |
|---|---|
| Red Hat pull secret | From [console.redhat.com](https://console.redhat.com/openshift/install/pull-secret) under an account entitled to OpenShift Platform Plus (§1) — saved locally and referenced via `pull_secret`'s `lookup('file', ...)` |
| SSH key pair for the staging host's own OS access | `ssh_key`/`ssh_private_key` — not related to the mirror-registry-internal SSH key `deploy_mirror_registry` generates for itself on the bastion |
| Confirmed RAID5 block device path on the actual racked hardware | `lvms_device_paths` — can't be known until the server exists; see §13 |

If a value above isn't a real per-environment value yet, `staging/inventory/inventory.yaml`
marks it with a `TODO:` comment — grep for `TODO:` there before a first run against a
new environment.

## 1. Target environment

| Item | Value |
|---|---|
| Topology | Single Node OpenShift — single server, single switch (default) or dual switch (opt-in), single bastion |
| Server | Dell PowerEdge R7725, iDRAC9/10 (Redfish), 768GB RAM |
| OS | RHEL 10 on both the staging host and the bastion — must match exactly, see Prerequisites above |
| Disks | 3x 3.2TB SSD + 2x 960GB NVMe, hardware RAID5 (≤6TB usable), no OCP-level storage replication on top |
| Networking | 1G. Single NIC per function by default; dual-switch active-backup bonding on the SNO node is opt-in (§5) |
| Install method | Agent-Based Installer (disconnected) |
| DNS / NTP | Customer-provided (Windows DNS, NTP server) — see §9 |
| Connectivity | Fully disconnected — the SNO node and bastion have no internet route at all |
| Subscription | OpenShift Platform Plus (entitles the operators used throughout) |

## 2. Two-host disconnected topology

This repo models the customer's own description of their network
("jumphost with internet → jumphost/disconnected bastion → cluster environment"), and
is itself split into two fully independent automation trees that mirror that
topology — `staging/` and `bastion/` (see the root `README.md`). Each tree only ever
runs against its own host as `localhost`; there is no assumption of a live network
path between the two, let alone a third controller with reach into both:

```
Internet ── staging host ──(physical media by default, rsync opt-in)── bastion ── SNO node
            (only internet-    (disconnected mirror registry,          (no internet route
             connected host,    DNS/NTP-adjacent services,              at all)
             runs staging/)     backup relay hop, runs bastion/)
```

| Role | Implementation |
|---|---|
| Staging host | Runs the `staging/` tree directly (`hosts: localhost`) — a real internet-connected host on the customer's network |
| Bastion | Runs the `bastion/` tree directly (`hosts: localhost`), once the staging-produced bundle has been copied over — the physical single bastion, no internet route |
| SNO node | The physical server, agent-based install |

The bastion needs real headroom, not just connectivity: `deploy_mirror_registry`
installs `mirror-registry`, which runs Quay+Redis+Postgres as concurrent containers.
A 4GB/no-swap test host hard-hung under that load — confirmed by the hypervisor's own
instance-status check as guest-level unresponsiveness, not a host fault — and needed
8GB to install cleanly. Size the physical bastion accordingly.

**8GB was only validated against the install itself, not a full sustained push** —
on a real customer run, the "disk to mirror" push (483 images, ~22 minutes) hit a
batch of `received unexpected HTTP status: 500 Internal Server Error` from the
registry's own bearer-token endpoint, spread across the run rather than one clean
cutoff (the release images, mirrored first, all succeeded; operator images, pushed
later/concurrently with heavier shared-layer dedup traffic, took the hit).

**Root cause confirmed**, directly on the customer's own bastion: `/var` was at 100%
utilization, not a RAM/CPU/connection-pool constraint as first suspected. Podman's
default storage root (`/var/lib/containers`) backs both `mirror-registry`'s own
Quay/Postgres/Redis containers and every blob `oc-mirror`/`podman`/`skopeo` stage
locally while copying — filling it up breaks container storage in a way that
surfaces as a registry-side `500 Internal Server Error`, not an obvious disk-full
error, which is what made it hard to diagnose from the customer side at first.
`deploy_mirror_registry` now fails fast up front with a free-space check rather
than discovering this ~20+ minutes into a push. It checks `/var`, podman's storage
root (where Quay's storage volume lives) and the oc-mirror cache. Each must have room
for the archive's size (twice over when both copies land on one filesystem) plus
`bastion_min_free_disk_gb` (default 100GB) of headroom. See that role's README.

`deploy_mirror_registry`'s push task also retries automatically (already-pushed
blobs are deduped/skipped on retry, so this is safe) — see that role's README. That
retry is still reasonable insurance for a genuinely transient overload, but it does
not fix a persistently full `/var`, which fails identically on every attempt — the
pre-flight check above is the actual fix for this failure mode.
**Sizing**: the bastion needs about twice the bundle's mirror content free for a
full push (the oc-mirror cache and Quay storage each hold a copy), plus the extracted
archive itself, on whichever filesystems those paths live.

It matters here because every content-movement mechanism in this repo (inbound
mirroring *and* backup export, §3/§8) depends on it: nothing ever assumes the
cluster, the bastion, or staging can reach each other over a live network by
default — each side acts on itself and, optionally, pushes outward.

## 3. Disconnected content mirroring (inbound)

See `architectural-decisions.md` §2 for full rationale. Pipeline:
`staging/staging/roles/common/stage_mirror_content` (staging host, "mirror to disk") →
`staging/roles/common/package_bastion_bundle` (archives content + binaries + the
entire `bastion/` tree + resolved config into one uncompressed `tar`; physical media by
default, rsync opt-in) → `bastion/roles/common/unpack_bastion_bundle` (bastion,
extracts the bundle) → `bastion/roles/common/deploy_mirror_registry` (bastion, "disk
to mirror" — installs `mirror-registry`/Quay and is what `generate_install_config`'s
`imageDigestSources`/`additionalTrustBundle` always point at, and whose generated
credentials `generate_install_config` also merges into `pullSecret` — without that,
nothing on the node can authenticate to pull images from it, which otherwise
manifests as bootstrapping silently timing out rather than a clear auth error). The
bastion has no internet route at all (§2), so it can't fetch the
`mirror-registry`/`oc-mirror`/`openshift-install`/`oc`/`helm`/`rclone` tool tarballs
itself either — `stage_mirror_content` downloads all of them on the
internet-connected staging host under `mirror_installers_dir` (all staging-side
working directories — oc-mirror workspace, installers, application content and the
`export/` directory holding the bundle files to carry across — sit under the single
`staging_root_dir`), and
`package_bastion_bundle`/`unpack_bastion_bundle` carry them over inside the bundle
the same way they carry the content archive; `deploy_mirror_registry` unarchives
`mirror-registry`/`oc-mirror` from that bundled local copy, and
`unpack_bastion_bundle` extracts `openshift-install`/`oc`/`helm`/`rclone` directly
into `bin_dir`. `helm` isn't used by this automation at all — it's staged purely so
the application teams have it available as a day-2 tool on the bastion once nothing
else can fetch it for them. `rclone` **is** used by this repo's own
`export_backup_from_noobaa`/`push_backup_to_internal_target` (§8) — confirmed live
gap, those two roles used to download it directly on the bastion itself, which has
no internet route either. The bundle also carries a minimal oc-mirror cache handoff
(`release-cache/`) that `deploy_mirror_registry`'s disk-to-mirror push needs for
`openshift/release`'s per-component images — oc-mirror v2's own archive format never
includes that content on its own (see `stage_mirror_content`'s README) — and a copy
of the operator's own SSH private key (`relay-key`), needed for the one return-trip
push the bastion can originate (the backup-export relay, §8) since that key
otherwise only ever lives on staging.

The bastion's own OS packages (`dnsmasq`/`httpd`, installed by
`bastion/roles/common/configure_bastion_services`) go through a related but
**separate** path: `bastion_packages`/`bastion_required_repos`/
`bastion_rpm_sync_method` are pinned once in `staging/inventory/inventory.yaml`
(single source for both `sync_bastion_rpms` and `configure_bastion_services`, which
otherwise had no way to stay in sync with each other).
`staging/roles/common/sync_bastion_rpms` (split out of
`stage_mirror_content` on 2026-11-17, at customer request — a full `reposync` can run
8+ hours on its own, and the customer wanted to run/re-run it independently of the
separate, also-hours-long oc-mirror "mirror to disk" step) mirrors each of
`bastion_required_repos` wholesale via `reposync` (`bastion_rpm_sync_method:
reposync`, the default) into `mirror_installers_dir/bastion-rpms` (one subdirectory
per repoid, each a real repo on its own since `reposync --download-metadata` carries
over the upstream `repodata/` directly) — a deliberate customer choice over a
narrower, smaller `dnf download --resolve` approach (`bastion_rpm_sync_method:
resolve`, left in place as an opt-in), after that approach was found to silently omit
a dependency already satisfied on staging itself (see `sync_bastion_rpms`'s README
for the full story). This output ships to the bastion as its **own** tar.gz
(`staging/roles/common/package_bastion_rpms_bundle` → `sno-bastion-rpms-*.tar.gz` →
`bastion/roles/common/unpack_bastion_rpms_bundle`), not inside the main bundle above —
so it can be refreshed independently without re-sending the much larger mirrored
content. Each half also has its own standalone playbook
(`staging/playbooks/sync-bastion-rpms.yaml`, `bastion/playbooks/unpack-bastion-rpms.yaml`)
alongside still being wired into the combined `stage-and-package.yaml`/
`provision-sno.yaml` flows. `configure_bastion_services` installs by package name
against each local repo's own metadata (`disablerepo: '*'`), since a direct `dnf
install` on the bastion itself fails (RHUI has no route either) — regardless of
which playbook most recently refreshed `bastion-rpms/`.

`oc_mirror_operator_packages` (`stage_mirror_content`'s default) controls which
operators get mirrored, built from `operator_catalog`/`odf_sub_packages` —
pinned once in `staging/inventory/inventory.yaml`, the single source for both what
oc-mirror fetches on staging and what each `bastion/roles/ocp/configure_*` role's own
`*_channel`/`*_catalog_source` default requests at install time. Each
`operator_catalog` entry has a `channel` and, for packages shipping outside the
default `redhat` index, a `catalog` (`certified`/`community`/`marketplace`) — see
`staging/inventory/inventory.yaml` for the confirmed values used by the roles below.
Every feature role below that installs an operator has a corresponding
`operator_catalog` entry; update that entry only, never a role's own
`defaults/main.yaml`. Every entry must pin an explicit `channel` — confirmed via
research: omitting it doesn't mean "catalog-default channel" the way an earlier
version of this repo assumed, it means oc-mirror mirrors the head of *every* channel
that package has ever published, a real contributor to excess mirror size.
`oc_mirror_operator_packages_extra` mirrors any additional operator this repo has no
built-in entry for — see `docs/cluster-upgrades.md` "Adding a new operator" for the
full procedure and how to avoid IDMS/ITMS conflicts with operators mirrored through a
separate, customer-owned process.

`oc-mirror` mirrors operators in fixed-size batches
(`oc_mirror_operator_batch_size`, default 5), not all at once — confirmed live,
mirroring many operators in a single invocation needs disk headroom proportional to
the whole batch's combined size at once, while the same content mirrored a few
operators at a time stays within the same disk limit. Additional images are mirrored
in their own final pass (or in the same pass, when there's only one operator batch), the cache can live on a separate volume
(`oc_mirror_staging_cache_dir`), and `oc_mirror_min_free_gb` fails the run early on low disk.
Each pass's archive tar is set aside and restored after the last pass (finished passes are recorded so a failed run resumes), because
oc-mirror replaces the tars on every run. Batching is per operator package and cache plus archive both stay on disk, so size
staging at roughly twice the content, plus the bundle unless
`bastion_bundle_remove_archive_tars` (on by default) moves the archive tars into it. After the first bundle each bundle is
incremental (only content not in an earlier packaged bundle), so bundles must be
applied in order. Each bundle carries a `bundle-info.json`. On the bastion,
`deploy_mirror_registry` refuses an incremental bundle when its cache has no record of
an earlier push. `unpack_bastion_bundle` removes the previous bundle's tars, but
refuses to replace one that was never pushed. `oc_mirror_force_restart` produces a
full bundle, and
`oc_mirror_cleanup_cache_after_bundle` (opt-in) frees the cache after packaging. See
`stage_mirror_content`'s README "Batched mirroring", "Disk sizing" and "Incremental
bundles".

Mirroring the operator content to the bastion's registry is necessary but not
sufficient — OLM still resolves every `Subscription` in this repo against the
cluster's three *default* CatalogSources (`redhat-operators`/`community-operators`/
`certified-operators`), which point at `registry.redhat.io`/
`registry.connect.redhat.com` out of the box and are unreachable here. Confirmed
live: left alone, those CatalogSource pods sit in `Init:ImagePullBackOff` forever and
every Subscription just never resolves. `bastion/roles/ocp/
configure_mirror_catalog_sources` (called once, right after the kubeconfig first
exists) fixes this: it applies the
`ImageDigestMirrorSet`/`ImageTagMirrorSet`/release-signature manifests oc-mirror v2
already generates under `{{ mirror_archive_dir }}/working-dir/cluster-resources/`,
disables OperatorHub's managed default sources (`disableAllDefaultSources: true` —
confirmed live, a plain `spec.image` patch against a default CatalogSource gets
silently reverted within seconds otherwise), and recreates all three *under the same
names* pointed at the mirrored index images, so every existing `source:
redhat-operators` etc. in this repo's Subscription templates keeps working
unmodified. It also waits for the resulting MachineConfigPool rollout (the IDMS/ITMS
content only takes effect once `/etc/containers/registries.conf` is re-rendered on
the node) before returning, so the Subscription tasks that immediately follow don't
race it.

`bastion/roles/common/check_cluster_health` runs last in `provision-sno.yaml`,
after that CatalogSource fixup: it checks ClusterOperators/Nodes/
MachineConfigPools/Pods, prints a pass/fail summary, and prints the equivalent
`oc` commands for the customer to re-check cluster health manually at any time.

`package_bastion_bundle` and (for backup export, §8) `package_staging_bundle`
default to physical media precisely because no live network path between staging and
the bastion is assumed. Where one genuinely exists (e.g. during initial bring-up
before the bastion is fully air-gapped), both support an opt-in one-directional
`rsync` push instead (`bastion_transfer_method`/`staging_transfer_method: rsync`) —
each side only ever pushes outward from itself, with no cross-host orchestration
needed, since staging and the bastion are independent automation runs rather than
two hosts one controller reaches at once.

Post-install, `bastion/roles/ocp/configure_onprem_quay` deploys a separate, long-term
on-cluster Quay for application images going forward — the bastion's
`mirror-registry` is install-time only. Deliberately **non-HA** (`quay_replicas: 1`,
`clair`/`mirror` components unmanaged) — no availability requirement at this scale,
and a smaller footprint matters more than registry redundancy on a true SNO. Keeps
its own dedicated single-instance Postgres+Redis (operator-managed) rather than
sharing any database the application stack brings with it, to avoid coupling Quay's
availability to the application's own database.

## 4. Storage

| Layer | Role | Purpose |
|---|---|---|
| Block (PVCs) | `bastion/roles/ocp/configure_lvms` | True-SNO default — carves the RAID5 volume (`lvms_device_paths`) into PVs for everything below that needs one |
| S3-compatible object storage | `bastion/roles/ocp/configure_mcg` | Standalone Multicloud Object Gateway (NooBaa), **no CephCluster** |

**Why standalone MCG, not full ODF/Ceph (`StorageCluster` mode):** the hardware
RAID5 array already provides disk-level redundancy. Running Ceph's own 3x
replication on top — even forced to `replica: 1` — adds OSD/mon/mgr operational
weight for no additional resiliency. Full ODF/Ceph is not implemented in this repo —
this is a true single-node deployment and will not scale out.

`configure_mcg` exposes `mcg_s3_endpoint`/`mcg_s3_access_key`/`mcg_s3_secret_key` as
facts for every other role that needs an S3 bucket (Loki, Tempo, the backup export
relay, and the application itself via its connectors).

**Storage classes**: `configure_lvms` creates two. `vg1` (LVMS's own, cluster-default,
`Delete` reclaim, immutable) is used by every infra component this repo itself
provisions today — LokiStack, TempoStack — and is also the class intended for the
application team's own non-stateful/re-creatable workloads. `vg1-retain` (a plain
`StorageClass` pointed at the same underlying `vg1` device class via topolvm's
`topolvm.io/device-class` parameter, `Retain` reclaim, not cluster-default) is
reserved for the application team's own stateful data they don't want to lose on
accidental deletion (their own Postgres/CNPG storage, etc.) — confirmed with the
customer 2026-12-01. The one exception on this repo's own side: `configure_mcg`
defaults its backing PVC to `vg1-retain`, since that PV-pool backs every S3 bucket in
the cluster (including OADP's own backups) and has no separate durable copy
elsewhere, so Retain closes the gap between `configure_oadp_backup`'s backup windows.
See `configure_lvms`'s README.

## 5. Networking

- **Application HTTP(S) ingress**: the default OCP Ingress Controller. SNO's single
  node IP serves this role directly — there is no API/Ingress VIP anywhere in this
  repo.
- **Non-HTTP TCP middleware**: `bastion/roles/ocp/configure_metallb` provisions an
  `IPAddressPool` (`metallb_address_pool`, a customer-provided range/CIDR) +
  `L2Advertisement` — this repo doesn't create any `LoadBalancer` Service itself. The
  application team's own stack (RabbitMQ/Postgres/Keycloak/Redis) is free to create
  its own `LoadBalancer` Services against the same pool if needed, outside this
  repo's control.
- **NIC bonding / switch topology**: `bastion/roles/baremetal/baremetal_generate_agent_iso`
  selects via `sno_network_topology` — `single_switch` (default): one NIC per
  function, no bonding, matching the production default topology. `dual_switch`
  (opt-in): bonds two NICs on the SNO node (`active-backup`) across two ToR switches
  for switch-level redundancy, requiring a second physical NIC on the server. This is
  **SNO-node-only** — the bastion's own NICs aren't configured by this automation at
  all (`baremetal_prepare_bastion` only validates reachability against pre-existing,
  pre-configured hardware), so bastion-side switch redundancy, if wanted, is a manual/
  physical concern outside this repo. See that role's README for the exact vars.

## 6. Logging, tracing & alerting

| Capability | Role(s) | Notes |
|---|---|---|
| Log storage | `bastion/roles/ocp/configure_lokistack` | Loki, S3-backed via `configure_mcg`. 30-day total retention (`loki_retention_days`), 7-day override on the `application` stream (`loki_hot_retention_days`) as the closest LokiStack approximation of a two-tier hot/total retention requirement — **not real storage tiering**, see the role's README. |
| Dashboards | `bastion/roles/ocp/configure_grafana` | Datasources wired to LokiStack, platform Prometheus (via `thanos-querier` + a `cluster-monitoring-view` token), and (if tracing is enabled) Tempo. |
| Storage dashboard | `bastion/roles/ocp/configure_storage_dashboard` | Custom Grafana dashboard filling the gap left by the OCP Console's Ceph-specific "Storage Cluster" dashboard not populating under standalone-MCG mode (no `CephCluster` exists — see §4 and `configure_mcg`'s README). PVC free-space panel enabled by default; LVM volume-group and NooBaa panels shipped `enabled: false` pending the same metric-name verification as `configure_custom_alerts`' `storage-lvms`/`storage-noobaa` groups. |
| External SIEM forwarding | `bastion/roles/ocp/configure_log_forwarding` | `ClusterLogForwarder` has two outputs side by side: a `lokiStack` output (`loki_output_enabled`, default `true`) — the production path — and an external syslog output (`log_forward_endpoint`). **The syslog output is a placeholder, not production-ready**: the real external SIEM target and its auth model (token vs. mTLS) aren't finalized, and the RBAC it needs isn't wired up yet (see role README). |
| Application tracing | `bastion/roles/ocp/configure_opentelemetry` | OpenTelemetry Collector (OTLP receiver) + Tempo, S3-backed via `configure_mcg`. Gives the application an OTLP endpoint to send traces to. |
| Email alerting | `bastion/roles/ocp/configure_alerting` | Patches the cluster Alertmanager config with an email receiver pointed at a customer-provided SMTP server (`alert_smtp_host`/`alert_email_to`). **Assumes direct network reachability** — same site, not internet; this role doesn't stand up a relay. Known limitation: replaces rather than merges any existing custom Alertmanager config (see role README). |
| Custom alert rules | `bastion/roles/ocp/configure_custom_alerts` | Data-driven `PrometheusRule` CRs applied to `openshift-monitoring` (platform Prometheus, no User Workload Monitoring needed) via the `custom_alert_rule_groups` list var — add a new alert domain by appending a list entry, not by writing a new role. Ships a `storage` group (enabled by default, single-node-tightened PVC-fill threshold) plus `storage-lvms`/`storage-noobaa` groups shipped `enabled: false` pending live-cluster confirmation of their metric names — see role README. |

## 7. Day 2 application platform

RabbitMQ, Postgres, Keycloak, and Redis (and their operators, where applicable) are
all deployed and managed by the application team's own stack — out of scope for this
repo, which only provisions the platform (storage, networking, backup, observability,
alerting) they run on top of. This repo mirrors none of their operators and creates
none of their CRs.

The application *images, manifests and helm charts* themselves reach the cluster
through the same disconnected path as everything else: on staging,
`stage_app_content` runs the customer's scripts to pull them from Harbor into
`app-content/` (tarred and shipped inside the bastion bundle); on the bastion,
`push_app_images_to_quay` runs the customer's push scripts to load the images into the
on-cluster Quay. Both script directories (`staging/scripts/app-content/`,
`bastion/scripts/app-images/`) are customer-supplied. This repo supplies the
execution, credentials, paths and transport, not the pull/push logic, and does not
create Quay users or organizations.

## 8. Backup, DR & external export

See [`backup-and-recovery.md`](backup-and-recovery.md) for the operational runbook
(concrete commands for routine backup, export, restore, and total-node-loss
recovery) — this section covers the design, not the step-by-step.

Two independent concerns:

1. **In-cluster backup/restore**: `bastion/roles/ocp/configure_oadp_backup` (OADP) targets
   the in-cluster NooBaa provided by `configure_mcg` — the only backend this role
   supports. An external cloud S3 bucket backend was considered early on but
   removed: **this deployment has no internet route at all**, so an external-S3
   backend would just time out. The role also creates a default Velero `Schedule` CR
   (`oadp_backup_schedule_name`/`oadp_backup_schedule_cron`/`oadp_backup_ttl`) — a
   once-daily, 30-day-retention backup as a general-purpose baseline, not a
   customer-confirmed RPO/RTO; override per environment once real targets are
   agreed. `oadp_backup_scope` (default `stateful`) scopes the backup to just
   `oadp_backup_stateful_namespaces` (default: `[]` — this repo doesn't deploy
   RabbitMQ/Postgres/Keycloak itself, so it doesn't know which namespace(s) hold
   their data; add them per-environment once known) with
   `includeClusterResources: false` — since this whole cluster is IaC-provisioned,
   re-creating Operators/Deployments/etc. via restore is redundant; only actual
   stateful bytes need backing up. **Known gotcha, confirmed live**: Velero treats an
   empty/unset `includedNamespaces` as "all namespaces," not "none" — until
   `oadp_backup_stateful_namespaces` is set per-environment, `stateful` scope
   silently backs up every namespace's resources (still excluding cluster-scoped
   ones). `oadp_backup_scope:
   platform` (disabled by default) restores the previous full-cluster behavior
   (`includedNamespaces: ["*"]`, `oadp_backup_excluded_namespaces`,
   `includeClusterResources: true`) for a one-off full-state snapshot; it isn't the
   recommended steady state. The bucket `backup_s3_bucket` writes to is created by
   this role via an `ObjectBucketClaim` (exact `bucketName`) — Velero's `aws` plugin
   doesn't create its target bucket itself. `bastion/roles/ocp/trigger_oadp_backup`
   (`bastion/playbooks/trigger-backup.yaml`) forces an ad-hoc `Backup` immediately,
   rather than waiting for the daily `Schedule` — useful for testing the export relay
   below without waiting for 02:00. `bastion/roles/ocp/trigger_oadp_restore`
   (`bastion/playbooks/trigger-restore.yaml`) restores from a named backup — set
   `trigger_oadp_restore_namespace_mapping` for a DR rehearsal that restores into a
   renamed namespace instead of overwriting the still-live original. Neither trigger
   role verifies application health post-restore, only Velero's own reported phase.
2. **External export, off the node entirely**: RAID5 protects against a single disk
   failing; it does nothing for losing the whole chassis. The customer wants the
   OADP backup bucket (and any application-created buckets) exported somewhere off
   the node — see below for scope. A genuine internet-reachable external S3 target
   is the **least likely** of the three export paths to actually exist on a
   deployment like this — don't assume it by default. The realistic options are
   manual removable media, or pushing to a backup system the customer already runs
   on the same disconnected network as the bastion.

**The cluster has no internet route** (§2), so external export cannot be a
continuously-running in-cluster CR (an earlier attempt at this — a NooBaa
`BackingStore` pointed directly at an external endpoint — was built, found to be
architecturally impossible, and removed; don't reintroduce it). Instead,
`bastion/playbooks/export-backup.yaml` always stages data on the bastion first
(`export_backup_from_noobaa`, same private network as the SNO node), then takes one
of three paths out, selected by `backup_egress_mode` (set per environment), run
periodically/on-demand — there's no always-on path, so this isn't part of the
initial setup playbooks:

- **`media`** (default): no further automation — manually copy the bastion's staged
  export to removable media (no API exists for "replicate a bucket to a USB
  drive"). Assumes nothing about what the customer's network allows, so it's the
  safe default.
- **`internal`**: `push_backup_to_internal_target` (runs on the bastion) pushes the
  staged data straight to the customer's on-prem backup system on the *same
  disconnected network* — no internet route needed. Prefer this over `network` once
  the customer's on-prem backup target is confirmed; it's the more realistic
  automated path for this kind of deployment.
- **`network`** / **`both`**: packages and relays data through the same two sides
  the inbound mirroring pipeline uses, reversed, all the way to the real external
  target:

  ```
  NooBaa (SNO node) → export_backup_from_noobaa (bastion, same private network)
                    → package_staging_bundle (bastion, reverse of package_bastion_bundle;
                       physical media by default, rsync opt-in)
                    → unpack_staging_backup_bundle + push_backup_to_external_target (staging,
                       the only side of this split with real internet)
                    → real external target
  ```

  Unlikely to apply on a genuinely disconnected production deployment — only use
  this if the customer has explicitly confirmed that outbound path exists. `both`
  also leaves the staged bastion copy in place for an additional manual media
  export.

Neither target has to be S3-compatible: `backup_internal_target_type`/
`backup_external_target_type` (default `s3`; also `smb` | `sftp` | `local`) select
which backend `push_backup_to_internal_target`/`push_backup_to_external_target` push to
via `rclone` — this hop is this repo's own code, not an OADP/Velero component, which
is what makes a non-S3 target possible here even though OADP's own
`BackupStorageLocation` is S3-only. `bastion/roles/ocp/configure_mcg_backup_export`
only validates the vars required for whichever mode and target type are active — it
applies no CRs. See `push_backup_to_internal_target`/`push_backup_to_external_target`'s
READMEs for the full per-type variable list.

**Scheduling it automatically**: `bastion/roles/ocp/configure_scheduled_backup_export`
runs an in-cluster `CronJob` that SSHes to the bastion and triggers
`export-backup.yaml` on a schedule, so this doesn't have to stay a manually-triggered
run. Only `media`/`internal` are supported here — `network`/`both` still require a
human-initiated run, since automating them would mean giving a cluster workload a
credential chain that eventually reaches the public internet, which the
fully-disconnected design above deliberately avoids. See that role's README for the
SSH-key trust-boundary tradeoff this introduces and how to restrict it.

**Restoring after total node loss**: exporting data off the node only matters if it
can come back. After total node loss, the re-provisioned cluster's NooBaa/Velero
`Backup` CRs are gone too — `bastion/playbooks/trigger-restore.yaml` has nothing to
restore from until the exported data is pulled back in. `bastion/playbooks/
restore-from-export.yaml` (plus, for `network`/`both`,
`staging/playbooks/retrieve-backup.yaml` first) reverses each egress path above,
pulling the data back and uploading it into the re-provisioned cluster's NooBaa so
Velero can see it again — see `configure_mcg_backup_export`'s README for the full
restore-path writeup. `media` mode has no automatable pull half here either, same as
export: physically copy the data from removable media back onto the bastion first.

**Export scope**: `export_backup_from_noobaa`'s `backup_export_buckets` defaults to
just the OADP backup bucket (`backup_s3_bucket`) — the bucket `configure_oadp_backup`
writes Velero backups to, including stateful-workload PV data captured via kopia.
Without this default, OADP's backups would never actually leave the node. App
buckets provisioned through an `ObjectBucketClaim` go in `backup_app_obcs` instead,
not `backup_export_buckets`. OADP backs up the claim object but not the bucket
contents, so the export is the only copy of that data. Each listed claim's bucket
is exported under `_obc/<namespace>/<name>`. On restore, `trigger_oadp_restore`
re-provisions the claim so NooBaa issues a new bucket, account and credentials,
reloads the exported data, and restarts the namespace's workloads.

**Log/metrics export is explicitly out of scope / not yet built** — don't assume
`backup_egress_mode` covers Loki data.

## 9. DNS and NTP

Customer-provided Windows DNS and NTP servers — not automated by this repo (the
`dns_server`/`ntp_server` inventory vars just point the node at them;
`bastion/roles/common/configure_bastion_services`'s dnsmasq is only used when no external DNS
is provided, e.g. a bare-metal lab run without customer DNS).

**DNS records the customer's DNS admin needs to create** against `base_domain`:

| Record | Points to | Used for |
|---|---|---|
| `api.<cluster_name>.<base_domain>` | SNO node IP | API access — must be created manually since there's no automated DNS provider on bare metal |
| `api-int.<cluster_name>.<base_domain>` | SNO node IP | internal API access (bootstrap/cluster-internal) |
| `*.apps.<cluster_name>.<base_domain>` | SNO node IP | application/console ingress (wildcard) |
| `mirror.<base_domain>` | bastion IP | the install-time mirror registry (`mirror_registry_quay_hostname`) |
| Application-specific hostnames | SNO node IP (via Route) or the MetalLB pool IP for LoadBalancer-exposed services | Entirely the application team's own responsibility (RabbitMQ, Postgres, Keycloak, and any other app components are deployed by their own stack, not this repo) — customer/app-team to finalize the exact list once their own Routes/Ingress are defined |

`additionalNTPSources` in `agent-config.yaml` is set from `ntp_server` when defined
(`bastion/roles/baremetal/baremetal_generate_agent_iso` — not
`generate_install_config`/`install-config.yaml`, confirmed live as a real bug: it
used to be rendered there instead, which `openshift-install` doesn't recognize as an
`InstallConfig` field, so a configured NTP server never actually took effect).

`bastion/roles/baremetal/baremetal_configure_chrony_server` is an optional,
disabled-by-default role for environments with no real NTP server to point
`ntp_server` at — it stands up chrony on the bastion itself as a local time source
(`local stratum`, no upstream) and opens the firewall for NTP. When enabled,
`ntp_server` should be set to the bastion's own IP so `additionalNTPSources` picks it
up as above.

## 10. Hardware provisioning

`bastion/roles/baremetal/baremetal_boot_node_via_bmc` mounts the agent ISO via BMC virtual
media and power-cycles the node — implemented and confirmed against real Dell
iDRAC9/10 hardware (PowerEdge R7725) using standard Redfish
(`community.general.redfish_command`/`redfish_info`), no vendor-specific payload
beyond the fixed iDRAC resource IDs and one firmware-variance workaround (see the
role's README).

`bastion/roles/baremetal/baremetal_destroy_sno` reuses the same virtual-media-mount
mechanism to boot a customer-supplied rescue image, then wipes `sno_root_device`
(now a required var for any bare-metal deployment) over SSH before cleaning up local
install artifacts for a fresh reinstall. **Unverified against real hardware** — see
that role's README "Known gaps," especially whether the generic `wipefs`/`sgdisk`
wipe command is sufficient for the real RAID controller's disk presentation, and that
no reference rescue image has been built/staged yet.

## 11. Support & lifecycle

- **Upgrades**: `bastion/roles/ocp/sno_upgrade`, quarterly or on-demand per the customer's
  stated cadence — concrete runbook in `docs/cluster-upgrades.md`. Single source of
  the OCP target is `openshift_version`; single source of each operator's target
  channel is `operator_catalog` (`staging/inventory/inventory.yaml`) — same pattern
  for both kinds of upgrade: bump the value, re-mirror (`stage-and-package.yaml` then
  `mirror-refresh.yaml`), then trigger the upgrade. Confirmed-live fix: this cluster
  is fully disconnected and has no route to the public update graph, so
  `ClusterVersion` can't resolve a bare version string to an image on its own —
  `stage_mirror_content` resolves the exact release image digest from the public
  graph while still on staging (real internet access) and carries it to the bastion,
  and `sno_upgrade` sets `desiredUpdate.image` directly from that, bypassing the
  graph-resolution problem entirely. `mirror-refresh.yaml` also re-runs
  `configure_mirror_catalog_sources` now, not just at initial install — otherwise a
  re-mirrored operator channel bump would never actually reach OLM's in-cluster
  `CatalogSource` (confirmed-by-design gap, see that role's README). Rollback is via
  OADP restore, not `oc adm upgrade` rollback — SNO has no second control plane to
  fail over to. The role's optional `oc adm prune images` step (`sno_upgrade_prune_images`,
  default off) only applies to the integrated image registry, which is disabled on
  bare metal, so it is a no-op here. Superseded content in the bastion's mirror
  registry is removed on request by `prune_mirror_registry`
  (`bastion/playbooks/prune-mirror-registry.yaml`, oc-mirror v2 delete, dry run by
  default with an estimate of the space freed, run from the extracted bundle so it uses the push's workspace and cache).
  Space returns after Quay's time machine window, which `deploy_mirror_registry` sets
  to `mirror_registry_tag_expiration` (default `3d`, Quay's own default is 2 weeks).
  The on-cluster Quay registry (`configure_onprem_quay`, application
  images) has a registry-wide auto-prune retention policy (default: newest 3 tags per
  repository, `quay_auto_prune_*`) — see that role's README "Image retention".
- **Node failure drill**: `bastion/roles/ocp/simulate_node_failure`, gated behind
  `simulate_node_failure_confirm: true`.
- **Must-gather / support escalation**: not yet automated as a role — customer's
  stated process is `oc adm must-gather`, then either open a Red Hat support ticket
  directly or route through their internal support org. Worth a small role if this
  needs to be repeatable/scripted; currently a manual runbook step.

## 12. Requirements traceability

Maps the customer's stated requirements (from the architecture/requirements review)
to the implementing automation, so gaps are visible rather than assumed covered.

| Requirement | Implementation | Status |
|---|---|---|
| S3-compatible storage, RAID5-backed | `configure_lvms` + `configure_mcg` | Built; NooBaa CRD field names flagged for live-cluster verification |
| 6TB RAID5, no OCP-level replication | MCG standalone (no CephCluster) | Built |
| External backup, no data loss tolerance for stateful app data | OADP (stateful-only scope by default) + `export-backup.yaml` relay, non-S3 targets supported | Built; log/metrics export not yet built |
| Loki + Grafana, 7-day/30-day retention | `configure_lokistack` + `configure_grafana` | Built; retention approximated via per-stream override, see §6 |
| OpenTelemetry application tracing | `configure_opentelemetry` | Built; operator package names flagged for verification |
| Email alerting | `configure_alerting` | Built; assumes direct SMTP reachability |
| Must-gather / support ticket workflow | — | Manual runbook only, not automated |
| Dell R7725, iDRAC10, agent-based install | `baremetal_boot_node_via_bmc`, `baremetal_generate_agent_iso` | Built; unverified against real hardware |
| Single/dual switch topology, opt-in NIC bonding on the SNO node | `sno_network_topology` in `baremetal_generate_agent_iso` | Built; unverified against real dual-NIC hardware |
| Customer DNS/NTP | `dns_server`/`ntp_server` inventory vars | Built; DNS record list documented in §9, not automated against the customer's Windows DNS |
| MetalLB VIP range | `configure_metallb` | Built; for non-HTTP TCP middleware only, not app ingress — confirm this matches customer intent for the range they provided |
| RabbitMQ, Postgres, Keycloak, Redis | — | Out of scope for this repo — deployed and managed by the application team's own stack, see §7 |
| Single node, single bastion, single switch | Two-host disconnected topology, §2 | Already-existing design |

## 13. Open items before first production run

Consolidated from the "verify against a live cluster" notes scattered across
individual role READMEs — resolve these on the first real run against mirrored
content / the actual hardware, don't assume they're already correct:

- ~~Operator catalog channel/package names: Loki, Grafana~~ — confirmed against the
  redhat/community operator indexes for `openshift_version: 4.22` via `oc-mirror list
  operators`: `loki-operator` is `stable-6.7` (redhat-operators); `grafana-operator`
  is `v5` (**community-operators**, not redhat-operators). `operator_catalog`
  (`staging/inventory/inventory.yaml`) supports a per-entry `catalog:` key so
  `stage_mirror_content` mirrors each from the right index.

  **These channel strings move, confirmed live, not just hypothetically**:
  `loki-operator`'s channel was `stable-6.6` when first confirmed here, then
  silently dropped from the catalog by a later mirror run — `oc-mirror` failed
  outright, with the real cause buried in its own per-component logs rather than
  surfaced clearly (prompted an error-message improvement in `stage_mirror_content`'s
  "Fail if the oc-mirror run itself failed" task). Re-verify with
  `oc-mirror list operators` **periodically, not just on an `openshift_version`
  bump** — a catalog refresh can drop an older channel on its own. Each pinned
  channel now lives in exactly **one** place — `operator_catalog` in
  `staging/inventory/inventory.yaml`, consumed by both `stage_mirror_content`'s
  mirror-side pin and the matching role's own `*_channel` default (what its
  `Subscription` actually requests at install time) — collapsing what used to be a
  two-file edit (see `stage_mirror_content`'s README) into one. The same pass also
  found `quay-operator` (`configure_onprem_quay`) missing from
  `oc_mirror_operator_packages` entirely — its `Subscription` requested a channel
  nothing had ever mirrored; added as `quay: { channel: stable-3.13 }`.
- OpenTelemetry/Tempo channel/package names — not yet independently confirmed
  (no error surfaced against these in the first real mirroring run, but that only
  confirms the package/channel *exist*, not that they're the intended ones).
- CRD field names: NooBaa standalone backing-store fields, LokiStack/TempoStack
  storage-secret and retention field paths.
- Generated Service name assumptions used for cross-role wiring (LokiStack
  query-frontend, Tempo distributor).
- `bastion/roles/baremetal/baremetal_boot_node_via_bmc` unverified against real iDRAC
  hardware.
- `sno_network_topology: dual_switch` (`bastion/roles/baremetal/baremetal_generate_agent_iso`)
  unverified against real dual-NIC hardware — the bonded nmstate syntax hasn't been
  tested against a live Agent-Based install yet.
- `mirror_registry_version` (`staging/inventory/inventory.yaml`, currently `2.0.12`)
  is a pinned point-in-time version, not a "latest" alias — Red
  Hat's own `latest/` path requires a cookie-based redirect a plain `get_url` can't
  follow. Re-verify against
  https://mirror.openshift.com/pub/cgw/mirror-registry/ before a production run if
  it's been a while; a stale pin still works (older `mirror-registry` versions remain
  downloadable), it just won't have newer fixes.
- Bastion `/var` sizing for a full "disk to mirror" push, not just the
  `mirror-registry` install itself — a real customer run's 483-image push hit
  intermittent `500 Internal Server Error` from the registry's bearer-token endpoint.
  **Confirmed root cause**: `/var` (backing podman's default container storage) was
  at 100% utilization on the customer's bastion, not a RAM/CPU constraint — see §2.
  `deploy_mirror_registry` now fails fast up front with a free-space check of each
  filesystem the push writes to (`/var`, podman's storage root, the oc-mirror cache),
  sized from the archive plus `bastion_min_free_disk_gb` headroom, before attempting
  the install or push.
