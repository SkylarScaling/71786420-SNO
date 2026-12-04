# configure_lokistack

## tl;dr

Installs the Loki Operator and a `LokiStack` custom resource for centralized
application/infrastructure/audit log storage and querying, backed by a NooBaa object
bucket for chunk storage.

### To use this correctly:

- Requires `configure_mcg` to have already run (see "Hard dependency" below).
- Don't move the Loki Operator's Subscription into `loki_namespace` — its CSV only
  supports the AllNamespaces InstallMode and would collide with
  `configure_log_forwarding`'s OperatorGroup there. See "Why the operator installs
  into a separate namespace" below.

## Full Details:

Sized for a single small SNO node (`1x.demo`, the smallest documented LokiStack
tier) rather than production log volumes — see
[`docs/architectural-decisions.md`](../../../docs/architectural-decisions.md).

## Hard dependency

Requires `roles/ocp/configure_mcg` to have already provisioned the standalone NooBaa
instance (namespace `openshift-storage`, StorageClass `openshift-storage.noobaa.io`)
that this role's `ObjectBucketClaim` targets — this role provisions its own bucket via
OBC (same pattern as `configure_onprem_quay`'s registry storage) rather than consuming
the `mcg_s3_*` facts directly.

## Variables

| Variable | Default | Notes |
|---|---|---|
| `loki_channel` | `"{{ operator_catalog.loki.channel }}"` | Single source is `operator_catalog.loki.channel` in `staging/inventory/inventory.yaml`, shared with `stage_mirror_content`'s mirrored pin. Loki Operator channels are dated/rolling — re-verify against the mirrored catalog periodically. |
| `lokistack_size` | `1x.demo` | Smallest documented LokiStack size tier; bump per-environment once real log volume is known. |
| `loki_retention_days` | `30` | Maps to `spec.limits.global.retention.days` — **verify field path** against a live `LokiStack` CRD. |
| `loki_hot_retention_days` | `7` | See "Retention model" below — this is an approximation, not a second storage tier. |
| `loki_bucket_name` | `{{ cluster_name }}-loki` | Name of the `ObjectBucketClaim` and generated bucket. |
| `loki_namespace` | `openshift-logging` | Where the `LokiStack` CR/storage secret/OBC live — shared with `configure_log_forwarding` so both roles' resources (and the Services `configure_grafana` references) live in one namespace. **Not** where the Loki Operator itself installs — see `loki_operator_namespace`. |
| `loki_operator_namespace` | `openshift-operators-redhat` | Where the Loki Operator's Subscription/OperatorGroup install — Red Hat's documented namespace for it, kept separate from `loki_namespace` on purpose (see below). |
| `loki_storage_class` | `{{ lvms_vg_name \| default('vg1') }}` | Block storage for LokiStack's own WAL/index PVCs — distinct from the NooBaa-backed object bucket. |
| `loki_lokistack_name` | `{{ cluster_name }}-loki` | **Must stay in sync** with `configure_grafana`'s Loki datasource and `configure_log_forwarding`'s `lokiStack` output — all three assume the same LokiStack-generated Service names. |
| `loki_ingestion_rate_mb` / `loki_ingestion_burst_mb` | `8` / `16` | `spec.limits.global.ingestion.ingestionRate`/`ingestionBurstSize` — confirmed live: `1x.demo`'s own built-in limits (4 MB/s) are too low for an initial backlog/audit-log volume, causing collector 429s. |
| `loki_per_stream_rate_mb` / `loki_per_stream_burst_mb` | `5` / `15` | `spec.limits.global.ingestion.perStreamRateLimit`/`perStreamRateLimitBurst` — same ingestion-limit fix as above. |

## Why the operator installs into a separate namespace

The Loki Operator's CSV only supports the AllNamespaces InstallMode (confirmed
against Red Hat's own install docs), which needs an OperatorGroup with no
`targetNamespaces` at all. Installing it into `loki_namespace` (`openshift-logging`)
would also collide with `configure_log_forwarding`'s `cluster-logging-operator`,
which already owns the one OperatorGroup OLM allows per namespace there
(`OwnNamespace`-scoped) — a second one fails with `TooManyOperatorGroups`, the same
conflict `configure_mcg` avoids in `openshift-storage` by reusing `configure_lvms`'s
OperatorGroup instead of creating its own. `openshift-operators-redhat` is Red Hat's
documented namespace for exactly this operator, so the Subscription/OperatorGroup
install there instead — the `LokiStack` CR, storage secret, and `ObjectBucketClaim`
all still live in `loki_namespace`, since AllNamespaces scope lets the operator
manage resources outside its own namespace.

## Retention model: how the 7-day/30-day requirement is approximated

LokiStack's CRD does not expose a distinct "hot tier" vs "total retention" concept.
The only supported knobs are:
- `spec.limits.global.retention.days`: a single global total-retention figure.
- `spec.limits.global.retention.streams[]`: optional per-stream (label-selector)
  overrides, each with their own day count.

This role sets the global figure to `loki_retention_days` (30) and adds one stream
override for `{log_type="application"}` set to `loki_hot_retention_days` (7), as the
closest available approximation of "hot" vs "total" — it is **not** a storage-tiering
mechanism (there's no separate hot/cold backend here, just a shorter deletion window
for one log stream). If the real requirement is genuinely a two-tier storage
architecture, that would need a different backend design entirely; confirm which
interpretation the customer actually needs.

## Confirmed-live fixes

- **Namespace creation**: this role now creates `loki_namespace` itself before the
  `ObjectBucketClaim` step, rather than assuming something else already created it —
  confirmed live: the OBC step failed outright ("namespace openshift-logging not
  found") when nothing had created it yet.
- **S3 TLS verification**: `spec.storage.tls.caName: openshift-service-ca.crt` —
  confirmed live: the Loki Compactor crashed (`x509: certificate signed by unknown
  authority`) connecting to NooBaa's S3 endpoint without it.
  `openshift-service-ca.crt` is a ConfigMap OpenShift auto-populates in every
  namespace with the current service CA bundle — no manual ConfigMap/injection step
  needed.
- **Single-replica everything**: `replicationFactor: 1` plus explicit `replicas: 1`
  on every `spec.template` component — confirmed live: on a single node, the
  ingester otherwise warns about requesting more replicas than the replication
  factor supports.
- **Ingestion limits** raised — see the ingestion vars above.

## Known gaps / needs live-cluster verification

- `loki_channel` placeholder — confirm exact channel string.
- `spec.limits.global.retention.days` field path — confirm against
  `oc explain lokistack.spec.limits` once the CRD is installed.
- `spec.storage.secret` field names (`access_key_id`, `access_key_secret`,
  `bucketnames`, `endpoint`, `region`) in `templates/loki-storage-secret.yaml.j2` —
  confirm against `oc explain lokistack.spec.storage.secret`.
- `spec.tenants.mode: openshift-logging` wires the gateway to OpenShift OAuth, which
  is what `configure_log_forwarding`'s `lokiStack` output type expects. However,
  `configure_grafana`'s Loki datasource in this scaffold points at the
  query-frontend Service directly (bypassing the gateway) for simplicity — verify
  that's actually reachable/authorized under this tenant mode on a live cluster, or
  switch the datasource to the gateway with a bearer token.
- LokiStack component (ingester/query-frontend/gateway) readiness isn't polled after
  creation — only the operator Deployment is waited on.
