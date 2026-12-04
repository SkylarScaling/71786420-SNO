# configure_custom_alerts

## tl;dr

A reusable, data-driven pattern for adding custom OCP alerting rules beyond what
ships with the platform. There's no separate "OpenShift alert" mechanism — OCP's own
built-in alerts (`KubePersistentVolumeFillingUp`, etc.) are ordinary Prometheus
`PrometheusRule` CRs, evaluated by the platform Prometheus the cluster-monitoring-
operator already runs. This role applies more of the same CR type, straight into
`openshift-monitoring` — no User Workload Monitoring (UWM) needed, since the
platform Prometheus already evaluates every `PrometheusRule` in its own namespace by
default.

### To use this correctly:

- Add a new alert domain by appending an entry to `custom_alert_rule_groups` — either
  in this role's own `defaults/main.yaml`, or by extending the list from
  `staging/inventory/inventory.yaml`'s `vars:` block (same override convention as
  `oc_mirror_additional_images`). One `PrometheusRule` CR (`custom-alerts-<name>`) is
  created per list entry.
- Set `enabled: false` on a group to skip it entirely without deleting it — used
  below for rules whose metric names haven't been confirmed against a live cluster.
  `storage-lvms`/`storage-noobaa` are now `enabled: true` (metric names confirmed
  live) but still use placeholder thresholds — see "Known gaps" before treating
  either as production-tuned.
- Alert annotations use Prometheus/Alertmanager's own Go-template syntax
  (`{{ $labels.foo }}`), which collides with Ansible/Jinja's `{{ }}` delimiters.
  Escape any literal `{{ }}` you add as `{{ '{{' }} $labels.foo {{ '}}' }}` — see the
  existing `storage` group entries for the pattern. Confirmed via dry-run render:
  without this escaping, Ansible's recursive variable templating tries to evaluate
  `$labels.foo` as Jinja and fails.
- This role only creates `PrometheusRule` CRs — alert *routing* (who gets notified)
  is `roles/ocp/configure_alerting`'s job, not this role's.

## Full Details:

## Why platform-only, no UWM

Enabling User Workload Monitoring would let app-team-authored `PrometheusRule`/
`ServiceMonitor` objects live in their own namespaces too, but nothing in this repo
needs that yet, and it's an extra feature-gate toggle this repo's style avoids
unless there's an actual requirement for it. The platform Prometheus's own
`ruleSelector`/`ruleNamespaceSelector` already match every `PrometheusRule` in
`openshift-monitoring` with no extra label required, so applying CRs there is enough.

## What it does

Loops over `custom_alert_rule_groups`, skips any entry with `enabled: false`, and
applies the rest as `PrometheusRule` CRs (`templates/prometheusrule.yaml.j2`) named
`custom-alerts-<group name>` in `openshift-monitoring`.

## Shipped alert groups

- **`storage`** (enabled by default): `PersistentVolumeSpaceCriticalSingleNode` —
  reuses the same `kubelet_volume_stats_available_bytes`/`..._capacity_bytes`
  metrics OCP's own `KubePersistentVolumeFillingUp` alert already relies on, so this
  is guaranteed to exist on any OCP cluster. Fires at a tighter, single-node-
  appropriate threshold (15% free, 10m) than OCP's generic multi-day
  `predict_linear`-based default — there's no second node to fail workloads over to
  here, so an earlier warning is worth more.
- **`storage-lvms`/`storage-noobaa`** (enabled, metric names confirmed live
  2026-12-01): two-tier (warning/critical) recommended defaults, matching the
  `storage` group's single-node-appropriate philosophy. Thresholds are still generic
  placeholders — see "Known gaps" below before treating either as tuned to this
  customer's real capacity/growth.

## Why percent-used, not percent-free

The original design compared an "available" metric against a "capacity" metric
(`available / capacity < threshold`). Once live metric names were confirmed, neither
component actually exposes a ready-made "available" number the way that assumed:

- LVMS/TopoLVM's `topolvm_volumegroup_available_bytes`/`size_bytes` (the original
  guess) do exist, but track the **LVM volume group** level — the thin pool claims
  its full `sizePercent` share of the VG at creation time, so this pair stays
  roughly flat over the cluster's life and won't reflect real day-to-day growth.
  `topolvm_thinpool_data_percent` tracks the thin pool's actual data fill instead,
  already expressed as 0-100 — no ratio calculation needed, and it's the metric that
  actually moves as PVCs are written to.
- NooBaa doesn't expose a free-bytes metric at all — confirmed live, the full
  `NooBaa_*` metric list has `NooBaa_system_capacity`/`NooBaa_total_usage` (capacity
  and usage), not capacity and available. So this group computes percent-used itself
  (`(usage / capacity) * 100 > threshold`) rather than reading a pre-computed ratio.

Both groups now compare a percent-**used** metric against a percent-**used**
threshold (fires when usage exceeds `storage_*_warning_threshold_pct`) — not
percent-free, despite the similar var names from before this was confirmed live.

## Known gaps / verify against a live cluster

- `storage_lvms_warning_threshold_pct` / `_critical_threshold_pct` (default `80`/`90`,
  percent **used**) and `storage_noobaa_warning_threshold_pct` / `_critical_threshold_pct`
  (same defaults): generic placeholders, not sized against this customer's actual
  RAID5/`vg1` capacity or real growth rate (LokiStack retention + OADP's backup
  cadence are the two biggest NooBaa consumers — see
  `configure_lokistack`/`configure_oadp_backup` — and now CNPG-managed Postgres, if
  deployed, is a third, independent consumer of the same physical `vg1` pool — see
  `configure_oadp_backup`'s "CNPG-managed Postgres"). A percentage threshold means
  something very different at 50GB free vs. 5GB free.
- `storage_noobaa_usage_metric` (`NooBaa_total_usage`): confirmed to exist, but not
  yet confirmed to be scoped specifically to this repo's one pv-pool backing store
  rather than some broader NooBaa-wide aggregate. Worth checking the metric's labels
  (`promtool`/a direct query) against what `configure_mcg` actually provisions
  before fully trusting it.

Enabling either group with a wrong metric name doesn't error at apply time —
Prometheus just never fires it, which is worse than an error (false confidence that
"no alerts" means "storage is fine"). Both groups are enabled now specifically so the
customer can verify they actually fire as expected against the live cluster —
treat the 80%/90% thresholds as provisional until real capacity/growth numbers are
confirmed and overridden in `staging/inventory/inventory.yaml`.
