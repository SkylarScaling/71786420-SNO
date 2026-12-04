# configure_grafana

## tl;dr

Installs the Grafana Operator and a minimal `Grafana` instance wired with `Loki`,
`Prometheus`, and (optionally) `Tempo` datasources — a single pane of glass for logs,
metrics, and traces on this SNO test harness.

### To use this correctly:

- **Hard dependency on `roles/ocp/configure_lokistack`**: the Loki datasources
  authenticate through that role's LokiStack gateway, tenant by tenant — see "Loki
  datasource" below.
- **Soft dependency on `roles/ocp/configure_opentelemetry`**: the Tempo datasource is
  only created when `opentelemetry_tempo_enabled` is true (default), so this role
  doesn't hard-fail when a given environment runs logging without tracing.
- `roles/ocp/configure_storage_dashboard` depends on this role's Prometheus
  datasource (by its CR name, `Prometheus`) already existing — run this role first.
- Grafana now runs in its own `grafana_namespace` (default `grafana`), not
  `configure_lokistack`'s — don't move it back into `openshift-logging`, see "Why
  Grafana has its own namespace" below.
- Adds a `ConsoleLink` to the OCP console's application menu pointing at Grafana's
  Route — see "ConsoleLink" below.

## Full Details:

## ConsoleLink

A `ConsoleLink` (`<cluster_name>-grafana`) is added to the OCP console's application
menu, under `console_link_section` (default `SNO Platform Tools` — same section name
`configure_onprem_quay`'s own ConsoleLink uses), pointing at Grafana's Route hostname.
Polls for the Route's `status.ingress` the same way `configure_onprem_quay` does for
Quay's, since the Grafana Operator creates it asynchronously after the `Grafana` CR.
**Confirmed live**: the `Grafana` CR's Route field is `spec.route.spec: {}`, not
`spec.route.enabled: true` — the latter is silently ignored by the reconciler (no
`spec` means no Route gets created at all), and the wait task must query the exact
operator-generated name (`{{ grafana_instance_name }}-route`), not just any Route in
the namespace.

## Prometheus datasource: connecting to platform monitoring

No OCP-native way exists for an external Grafana to read platform Prometheus data
without going through `thanos-querier` with a bearer token — this role follows the
standard Red Hat-documented pattern: a ServiceAccount
(`{{ grafana_instance_name }}-prometheus-reader`) bound to the built-in
`cluster-monitoring-view` ClusterRole, with a manually-created
`kubernetes.io/service-account-token` Secret (still supported on OCP for exactly this
use case) providing a long-lived bearer token. The datasource targets
`thanos-querier.openshift-monitoring.svc.cluster.local:9091` directly (the in-cluster
Service, not the external Route — Grafana already runs in-cluster) with
`tlsSkipVerify: true`. That's a deliberate simplicity tradeoff for this test harness
— not a production hardening recommendation; a real deployment should trust the
service-ca bundle instead of skipping verification.

## Why Grafana has its own namespace

Confirmed live: `openshift-logging` already holds `configure_log_forwarding`'s
Cluster Logging OperatorGroup, and OLM allows only one OperatorGroup per namespace —
installing the Grafana Operator there too fails with `TooManyOperatorGroups`, the
same conflict class `configure_lokistack`/`configure_mcg` avoid for their own
operators. `grafana_namespace` (default `grafana`) is now independent of
`loki_namespace`/`tempo_namespace`, both of which this role references directly when
building datasource URLs.

## Loki datasource: gateway, not query-frontend

Confirmed live: going directly to the query-frontend Service wasn't
reachable/authorized under `configure_lokistack`'s `spec.tenants.mode:
openshift-logging`. This role now creates one `GrafanaDatasource` per entry in
`loki_datasource_tenants` (default `application`/`infrastructure`/`audit`), each
pointed at the LokiStack gateway (`loki_gateway_service`) with the tenant name in the
URL path, authenticating with a bearer token from a dedicated ServiceAccount
(`grafana_loki_sa_name`) bound to two ClusterRoles created by
`grafana-loki-rbac.yaml.j2`: `grafana-loki-logs-reader` (the
`loki.grafana.com`/`logs` permission the gateway itself checks) and
`grafana-loki-namespace-reader` (namespace/project list, needed for Explore's
namespace picker). `loki_default_tenant` picks which one is `isDefault`.

## Tempo datasource: also gateway, not query-frontend

Same reasoning and same ServiceAccount/token as the Loki datasources above: the
Tempo datasource goes through `configure_opentelemetry`'s TempoStack gateway
(`tempo-{{ tempo_stack_name }}-gateway`), tenant-scoped via `tempo_tenant_name` in
the URL path, authenticating with `grafana_loki_token_secret`'s bearer token against
the `tempostack-traces-reader` ClusterRole `grafana-loki-rbac.yaml.j2` binds to that
same ServiceAccount (gated by `opentelemetry_tempo_enabled`, since that ClusterRole
doesn't exist unless `configure_opentelemetry` creates it). See that role's README
"Tempo gateway and RBAC" for the full picture, including the collector-side export
path and ServiceAccount naming it shares with this binding.

## Variables

| Variable | Default | Notes |
|---|---|---|
| `grafana_channel` | `"{{ operator_catalog.grafana.channel }}"` | Single source is `operator_catalog.grafana` in `staging/inventory/inventory.yaml`, shared with `stage_mirror_content`'s mirrored pin. |
| `grafana_namespace` | `grafana` | Own namespace — see "Why Grafana has its own namespace". |
| `grafana_storage_size` / `grafana_storage_class` | `5Gi` / `vg1` | Grafana's own PVC for dashboard/config persistence across restarts. |
| `grafana_memory_request` / `grafana_memory_limit` | `512Mi` / `2Gi` | Container resources on the `Grafana` CR's `deployment.spec.template`. |
| `grafana_instance_name` | `{{ cluster_name }}-grafana` | Name of the `Grafana` CR and the label selector used by its `GrafanaDatasource`s. |
| `grafana_loki_sa_name` / `grafana_loki_token_secret` | `grafana-loki-reader` / `grafana-loki-reader-token` | ServiceAccount/token Secret Grafana uses to authenticate to the Loki gateway. |
| `loki_lokistack_name` / `loki_namespace` | `{{ cluster_name }}-loki` / `openshift-logging` | **Must match** `configure_lokistack`'s values of the same name. |
| `loki_gateway_service` / `loki_gateway_port` | `{{ loki_lokistack_name }}-gateway-http` / `8080` | LokiStack-generated gateway Service — see "Loki datasource" above. |
| `loki_datasource_tenants` / `loki_default_tenant` | `[application, infrastructure, audit]` / `application` | One `GrafanaDatasource` per tenant — see "Loki datasource" above. |
| `tempo_stack_name` / `tempo_namespace` | `{{ cluster_name }}-tempo` / `openshift-opentelemetry` | **Must match** `configure_opentelemetry`'s values of the same name. |
| `tempo_tenant_name` | `dev` | **Must match** `configure_opentelemetry`'s value of the same name — see "Tempo datasource" above. |
| `opentelemetry_tempo_enabled` | `true` | Gates the Tempo datasource creation. |

## Known gaps / needs live-cluster verification

- The Tempo gateway Service name (`tempo-{{ tempo_stack_name }}-gateway`) is an
  *assumed* TempoStack-generated name — verify against `oc get svc -n
  {{ tempo_namespace }}` after the CR reconciles. See also
  `configure_opentelemetry`'s README for the `service-ca.crt` mount caveat on the
  collector side of the same gateway.
- No readiness wait on the `Grafana` CR's own Deployment or on the `GrafanaDatasource`
  reconcile status — only the operator Deployment is polled.
