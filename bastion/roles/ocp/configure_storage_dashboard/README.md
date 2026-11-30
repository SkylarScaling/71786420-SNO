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
- One panel (PVC free space) is enabled by default — it uses
  `kubelet_volume_stats_available_bytes`/`_capacity_bytes`, a standard Kubernetes
  metric, safe to ship without live-cluster verification.
- Two more panels (LVM volume-group space, NooBaa system health) are included but
  `enabled: false` — see "Known gaps" below before flipping them on.
- Panels are data-driven (`storage_dashboard_panels`, same shape as
  `configure_custom_alerts`' `custom_alert_rule_groups`) — add or enable more by
  editing `defaults/main.yaml`, not the template.

## Full Details:

## Known gaps / needs live-cluster verification

`topolvm_volumegroup_available_bytes`/`_size_bytes` (LVM volume-group panel) and
`NooBaa_system_health` (NooBaa panel) are the same unverified placeholder metric
names already tracked in `roles/ocp/configure_custom_alerts`' README for its
`storage-lvms`/`storage-noobaa` alert groups — confirm both against the OCP
console's Observe > Metrics page (or `oc exec` into a Prometheus pod) once a live
cluster is reachable, and resolve this role's panels and that role's alerts
together, since they depend on the same metric names.

## Legend-template escaping

`legend` values use Grafana's own `{{ '{{' }} label_name {{ '}}' }}` template syntax,
not Jinja — same Ansible-vs-Grafana-template-syntax collision
`configure_custom_alerts` already documents, and the same escaping fix
(`{{ '{{' }} ... {{ '}}' }}` in `defaults/main.yaml`) is used here for the same
reason.
