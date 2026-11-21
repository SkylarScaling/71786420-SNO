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
  **Don't enable `storage-lvms`/`storage-noobaa` without reading "Known gaps" first.**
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

## Known gaps / verify against a live cluster

- **`storage-lvms`** (ships `enabled: false`): `LVMVolumeGroupSpaceLow`/
  `...Critical` assume LVMS (built on TopoLVM) exposes `topolvm_volumegroup_available_bytes`/
  `topolvm_volumegroup_size_bytes` per volume group/device class, scraped by a
  `ServiceMonitor` the LVMS operator sets up itself. Neither the metric names nor
  whether a `ServiceMonitor` exists out of the box have been confirmed against a live
  cluster. Before enabling: `oc exec` into a Prometheus pod (or use the OCP console's
  Observe > Metrics page) and confirm the metric exists and matches `vg1` (this
  repo's default volume group, `lvms_vg_name`); adjust `expr:`'s label matchers if the
  real metric/label names differ, then flip `enabled: true`.
- **`storage-noobaa`** (ships `enabled: false`): `NooBaaBackingStoreSpaceLow`'s
  `expr:` (`NooBaa_system_health < 1`) is a placeholder — NooBaa's real
  capacity/health metric names (and whether they're scraped by default without extra
  `ServiceMonitor` wiring) haven't been confirmed against a live cluster. Confirm via
  the same metrics-browser approach as above before enabling; the real alert should
  probably key off a NooBaa capacity-percentage metric once one is confirmed, not
  just an overall health gauge.
