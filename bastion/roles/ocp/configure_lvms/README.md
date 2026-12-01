# configure_lvms

Installs the LVM Storage (LVMS) operator and creates an `LVMCluster` — the storage
backend most SNO deployments run.

## Why not ODF here

OpenShift Data Foundation in compact mode requires 3 nodes for Ceph quorum — it isn't
applicable to a true single-node cluster. A storage architecture review that weighs
ODF vs. LVMS (node-local storage, snapshot handling, portability, disk/node failure
recovery) is a desk analysis, not something this repo automates; LVMS is the only
operator actually installed and tested here.

## Platform monitoring needs an explicit opt-in label

**Confirmed live**: LVMS's `lvms-operator-metrics-monitor` `ServiceMonitor` (and
`configure_mcg`'s `noobaa-mgmt-service-monitor`, same namespace) existing is not
enough on its own for platform Prometheus to actually scrape them — a live cluster
showed zero `topolvm_*`/`NooBaa_*` metrics anywhere in platform Prometheus's full
metric list despite both `ServiceMonitor`s being present. The `openshift-storage`
namespace was missing the `openshift.io/cluster-monitoring: "true"` label — same
opt-in platform Prometheus requires for any non-default namespace's `ServiceMonitor`s
to be picked up, same fix already applied to `configure_grafana`/
`configure_log_forwarding`'s own namespaces. This role creates the namespace first
(before `configure_mcg` runs), so the label is set here, not duplicated there.

## Variables

- `lvms_device_paths`: list of block devices to use (e.g. `['/dev/nvme1n1']`). Leave
  empty to let LVMS auto-discover unused disks — fine for AWS testing with an extra
  EBS volume attached, but set explicitly for a real bare-metal server.
- `lvms_vg_name`, `lvms_thin_pool_name`: naming only.
- `lvms_retain_storage_class_enabled` (default `true`), `lvms_retain_storage_class_name`
  (default `{{ lvms_vg_name }}-retain`): see "Retain-policy StorageClass" below.

## Retain-policy StorageClass

LVMS/topolvm's own per-deviceClass StorageClass (`vg1`) has an immutable
`reclaimPolicy: Delete` — it can't be edited in place once created. Rather than add a
second `LVMCluster` deviceClass (which would carve out a second, separate physical
thin pool for no real benefit), this role also creates a plain `StorageClass` object
(`templates/retain-storageclass.yaml.j2`) with `reclaimPolicy: Retain` that points at
the **same** underlying device class via topolvm's own `parameters.topolvm.io/
device-class` field — so it shares `vg1`'s actual storage, just with different
reclaim semantics.

**Intended usage split (confirmed with the customer 2026-12-01)**: `vg1` is the
cluster-default StorageClass (`default: true` on the `LVMCluster` deviceClass) and is
what every infra component this repo itself provisions uses today — LokiStack,
TempoStack, and anything else this automation creates a PVC for. `vg1-retain` is
reserved for the application team's own stack to provision PVCs against for stateful
data they don't want to lose on accidental deletion (their own Postgres/CNPG storage,
etc.) — this repo doesn't create any PVC against it on the application team's behalf,
it's offered to them to use directly. **One deliberate exception**:
`roles/ocp/configure_mcg` defaults its own backing PVC to `vg1-retain`, not `vg1`,
since that PV-pool backs every S3 bucket this repo itself creates — including OADP's
own backups — and has no separate durable copy elsewhere; that predates and is
independent of the application-team usage split above.
