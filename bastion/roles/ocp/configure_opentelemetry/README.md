# configure_opentelemetry

## tl;dr

Installs the (Red Hat build of) OpenTelemetry Operator and Tempo Operator, an
`OpenTelemetryCollector` with an OTLP receiver, and a `TempoStack` for trace storage —
giving applications on this SNO cluster an OTLP endpoint to send distributed traces to,
and wiring those traces into the same observability stack as `configure_lokistack`/
`configure_grafana`.

### To use this correctly:

- Requires `configure_mcg` to have already run (see "Hard dependency" below).
- Both operators' OperatorGroups use AllNamespaces (`spec: {}`) — based on Red Hat's
  documented install steps, not a confirmed CSV check (see "OperatorGroup scoping"
  below). If either Subscription is ever rejected with `OwnNamespace InstallModeType
  not supported`, that confirms it; if instead it's accepted but behaves oddly,
  that's a sign this assumption needs revisiting.
- If you split `tempo_namespace` from `otel_namespace`, Tempo gets its own
  Namespace/OperatorGroup automatically — don't also hand-create one, see
  "OperatorGroup scoping" below.

## Full Details:

## Hard dependency

Requires `roles/ocp/configure_mcg` to have already provisioned the standalone NooBaa
instance (namespace `openshift-storage`, StorageClass `openshift-storage.noobaa.io`)
that this role's Tempo `ObjectBucketClaim` targets — identical pattern to
`configure_lokistack`'s and `configure_onprem_quay`'s OBCs.

## Where applications send traces

Point application OTLP exporters at the Collector Service:
- gRPC: `{{ otel_collector_name }}-collector.{{ otel_namespace }}.svc.cluster.local:4317`
- HTTP: `{{ otel_collector_name }}-collector.{{ otel_namespace }}.svc.cluster.local:4318`

(The OpenTelemetry Operator generates a `<CR name>-collector` Service for a
`mode: deployment` `OpenTelemetryCollector` — verify the exact name against
`oc get svc -n {{ otel_namespace }}` once the operator reconciles it.)

## Tempo gateway and RBAC

Confirmed live: direct access to the TempoStack's query-frontend wasn't
reachable/authorized once `spec.tenants.mode: openshift` is set (needed for RBAC-gated
multi-tenant trace access, the same reasoning as `configure_lokistack`'s tenant
gateway). This role now enables `template.gateway` and disables
`template.queryFrontend.jaegerQuery` (the gateway replaces direct Jaeger UI access),
and creates `tempostack-traces-write`/`tempostack-traces-reader` ClusterRoles via
`tempo-rbac.yaml.j2`, binding the write role to the Collector's own ServiceAccount
(`{{ otel_collector_name }}-collector`). `configure_grafana` binds the reader role to
its own Loki/Tempo reader ServiceAccount — see that role's README.

The Collector's own `otlp_grpc` exporter now goes through the gateway
(`tempo-{{ tempo_stack_name }}-gateway`) with a bearer-token authenticator (its own
pod ServiceAccount token) and `X-Scope-OrgID: {{ tempo_tenant_name }}`, replacing the
old insecure direct-to-distributor export. **Needs live verification**: the
exporter's `tls.ca_file` points at
`/var/run/secrets/kubernetes.io/serviceaccount/service-ca.crt`, which is not one of
the files OpenShift projects into a pod's default ServiceAccount token volume (only
`token`/`ca.crt`/`namespace` are) — confirm whether this path actually exists on a
live collector pod, or whether the `OpenTelemetryCollector` CR needs an explicit
`spec.volumes`/`volumeMounts` entry mounting the `openshift-service-ca.crt` ConfigMap
there.

## Grafana wiring

`roles/ocp/configure_grafana`'s Tempo `GrafanaDatasource` goes through the gateway
above, the same way its Loki datasources do (`tempo_stack_name`/`tempo_namespace`
must match `configure_grafana`'s values of the same name). Set
`opentelemetry_tempo_enabled: false` in both roles together to skip tracing entirely
for an environment.

## OperatorGroup scoping

Both `otel-subscription.yaml.j2` and `tempo-subscription.yaml.j2` use AllNamespaces
(`spec: {}`), not `targetNamespaces` — Red Hat's own install docs for both operators
show their OperatorGroup with no `targetNamespaces` at all, matching the
`OwnNamespace`-unsupported bug class confirmed live for MetalLB and the Loki
Operator (see `configure_metallb`'s and `configure_lokistack`'s READMEs). This
hasn't been confirmed against the literal CSV `installModes` the way those two were
(Red Hat's build isn't in the public bundle repos), so if a live run ever rejects
either Subscription on InstallMode grounds despite this, that's new information —
update this note.

`tempo_namespace` defaults to `{{ otel_namespace }}` (same namespace as the
OpenTelemetry Collector operator) — `tempo-subscription.yaml.j2` only creates its
own Namespace/OperatorGroup when `tempo_namespace` differs from `otel_namespace`;
otherwise it reuses the OperatorGroup `otel-subscription.yaml.j2` already created.
Two separately-named OperatorGroups in the same namespace fail with
`TooManyOperatorGroups` regardless of InstallMode — same conflict `configure_mcg`
avoids in `openshift-storage` by reusing `configure_lvms`'s OperatorGroup instead of
creating its own.

## Variables

| Variable | Default | Notes |
|---|---|---|
| `otel_namespace` | `openshift-opentelemetry` | Namespace for both the Collector operator/CR and (by default) Tempo. |
| `otel_channel` | `"{{ operator_catalog.opentelemetry.channel }}"` | Single source is `operator_catalog.opentelemetry.channel` in `staging/inventory/inventory.yaml`, shared with `stage_mirror_content`'s mirrored pin. |
| `tempo_namespace` | `{{ otel_namespace }}` | Deliberately shared with the Collector's namespace — simplest for a single small cluster; override to split them. |
| `tempo_channel` | `"{{ operator_catalog.tempo.channel }}"` | Single source is `operator_catalog.tempo.channel` in `staging/inventory/inventory.yaml`, shared with `stage_mirror_content`'s mirrored pin. |
| `tempo_bucket_name` | `{{ cluster_name }}-tempo` | Name of the Tempo `ObjectBucketClaim`/bucket. |
| `tempo_size` | `1x.extra-small` | Smallest documented TempoStack size tier; bump per-environment once real trace volume is known. |
| `tempo_stack_name` | `{{ cluster_name }}-tempo` | **Must match** `configure_grafana`'s `tempo_stack_name`. |
| `tempo_storage_class` | `{{ lvms_vg_name \| default('vg1') }}` | Block storage for TempoStack's own local/WAL storage. |
| `tempo_tenant_name` / `tempo_tenant_id` | `dev` / fixed UUID | Single-tenant config for the TempoStack gateway's RBAC — see "Tempo gateway and RBAC" above. |
| `opentelemetry_tempo_enabled` | `true` | Master switch; `configure_grafana` reads the same var name to gate its Tempo datasource. |
| `otel_collector_name` | `{{ cluster_name }}-otel-collector` | Name of the `OpenTelemetryCollector` CR. |

## Known gaps / needs live-cluster verification

- Subscription package names `opentelemetry-product` and `tempo-product` are the
  typical Red Hat OperatorHub names for these builds — **verify** against the
  mirrored catalog; these have been known to change during rebrands.
- The Collector's exporter endpoint (`tempo-{{ tempo_stack_name }}-gateway`) is an
  *assumed* TempoStack-generated gateway Service name — verify against `oc get svc`
  once the Tempo Operator CRD is installed, naming has shifted across operator
  releases. See also the `service-ca.crt` mount caveat under "Tempo gateway and
  RBAC" above.
- `templates/tempo-storage-secret.yaml.j2` field names (`access_key_id`,
  `access_key_secret`, `bucket`, `endpoint`) — verify against
  `oc explain tempostack.spec.storage.secret` on a live cluster.
- No readiness wait on the TempoStack's other component Deployments (distributor,
  ingester, compactor, query-frontend) or the Collector Deployment — only the two
  operator Deployments and the gateway are polled.
- The `tempo-operator-controller-manager` vs `tempo-operator-controller` Deployment
  name used in the wait task is a best guess at the operator's generated name —
  confirm against `oc get deploy -n {{ tempo_namespace }}` and adjust if it differs.
