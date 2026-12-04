# configure_storage_dashboard

## tl;dr

Adds a custom "Storage" Grafana dashboard — fills the visibility gap left by the OCP
Console's "Storage Cluster" dashboard not populating under this repo's standalone-MCG
deployment (no `CephCluster` CR exists, so that Ceph-specific dashboard has nothing
to query — see `roles/ocp/configure_mcg`'s README for why standalone mode was
chosen).

### To use this correctly:

- **Hard dependency on `roles/ocp/configure_grafana`** having already run — this
  role's dashboard panels reference that role's `Prometheus` `GrafanaDatasource` by
  name; running this first will create a dashboard with a dangling datasource
  reference.
- All three panels are enabled: PVC free space (`kubelet_volume_stats_*`, a standard
  Kubernetes metric, always safe), plus LVM thin pool fill and NooBaa backing-store
  fill, both confirmed live 2026-12-01 — see "Known gaps" below, their displayed
  numbers are correct but not yet meaningfully "tuned" to anything (no thresholds
  here, unlike the matching alerts).
- Panels are data-driven (`storage_dashboard_panels`, same shape as
  `configure_custom_alerts`' `custom_alert_rule_groups`) — add or enable more by
  editing `defaults/main.yaml`, not the template.

## Full Details:

## Why grafana_namespace/grafana_instance_name are duplicated here

This role's templates reference `grafana_namespace`/`grafana_instance_name`, both
`configure_grafana`'s own defaults — but playbooks in this repo use `include_role`,
not `roles:`, so role defaults don't leak between sibling roles in the same play.
Confirmed live: this role failed to find those variables until they were added
directly to its own `defaults/main.yaml` too. Keep both copies in sync if either
value ever changes.

## Known gaps / needs live-cluster verification

`topolvm_thinpool_data_percent` (LVM panel) and
`(NooBaa_total_usage / NooBaa_system_capacity) * 100` (NooBaa panel) are the same
metrics `roles/ocp/configure_custom_alerts`' `storage-lvms`/`storage-noobaa` alert
groups now use — confirmed to exist live 2026-12-01 (see that role's README "Why
percent-used, not percent-free" for why these two specific metrics were chosen over
the original available/capacity guesses). `NooBaa_total_usage` is confirmed to
exist but not yet confirmed to be scoped to this repo's one pv-pool backing store
specifically — keep this role's panel expression and that role's alert expression in
sync if that turns out to need a different metric/label selector.

## Legend-template escaping

`legend` values use Grafana's own `{{ '{{' }} label_name {{ '}}' }}` template syntax,
not Jinja — same Ansible-vs-Grafana-template-syntax collision
`configure_custom_alerts` already documents, and the same escaping fix
(`{{ '{{' }} ... {{ '}}' }}` in `defaults/main.yaml`) is used here for the same
reason.
