# configure_grafana

## tl;dr

Installs the Grafana Operator and a minimal `Grafana` instance wired with `Loki`,
`Prometheus`, and (optionally) `Tempo` datasources — a single pane of glass for logs,
metrics, and traces on this SNO test harness.

### To use this correctly:

- **Hard dependency on `roles/ocp/configure_lokistack`**: the Loki datasource assumes
  that role's LokiStack CR (`loki_lokistack_name`, default `{{ cluster_name }}-loki`)
  already exists, and targets its generated query-frontend Service directly.
- **Soft dependency on `roles/ocp/configure_opentelemetry`**: the Tempo datasource is
  only created when `opentelemetry_tempo_enabled` is true (default), so this role
  doesn't hard-fail when a given environment runs logging without tracing.
- `roles/ocp/configure_storage_dashboard` depends on this role's Prometheus
  datasource (by its CR name, `Prometheus`) already existing — run this role first.

## Full Details:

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

## Variables

| Variable | Default | Notes |
|---|---|---|
| `grafana_channel` | `"{{ operator_catalog.grafana.channel }}"` | Single source is `operator_catalog.grafana` in `staging/inventory/inventory.yaml`, shared with `stage_mirror_content`'s mirrored pin. |
| `grafana_namespace` | `openshift-logging` | Reuses `configure_lokistack`'s namespace — simplest layout for a single small cluster. |
| `grafana_instance_name` | `{{ cluster_name }}-grafana` | Name of the `Grafana` CR and the label selector used by its `GrafanaDatasource`s. |
| `loki_lokistack_name` | `{{ cluster_name }}-loki` | **Must match** `configure_lokistack`'s value of the same name. |
| `loki_query_service` / `loki_query_port` | `{{ loki_lokistack_name }}-query-frontend-http` / `3100` | Derived LokiStack Service name/port — see caveat below. |
| `tempo_stack_name` | `{{ cluster_name }}-tempo` | **Must match** `configure_opentelemetry`'s TempoStack name. |
| `tempo_query_service` / `tempo_query_port` | `{{ tempo_stack_name }}-query-frontend` / `3200` | Derived TempoStack Service name/port — verify against a live cluster. |
| `opentelemetry_tempo_enabled` | `true` | Gates the Tempo datasource creation. |

## Known gaps / needs live-cluster verification

- The Loki datasource points at the LokiStack's query-frontend Service directly,
  bypassing the tenant gateway that `configure_lokistack`'s
  `spec.tenants.mode: openshift-logging` sets up. This is simplest for a one-off test
  cluster but may not actually be reachable/authorized — see
  `configure_lokistack`'s README for the same caveat. If it isn't, switch this
  datasource to the gateway Service with a bearer-token auth block instead.
- `loki_query_service`/`tempo_query_service` Service-name conventions
  (`<name>-query-frontend-http` / `<name>-query-frontend`) are the documented
  LokiStack/TempoStack naming patterns but haven't been confirmed against a live
  cluster for the exact operator versions in use — verify with
  `oc get svc -n {{ grafana_namespace }}` after those CRs reconcile.
- No readiness wait on the `Grafana` CR's own Deployment or on the `GrafanaDatasource`
  reconcile status — only the operator Deployment is polled.
