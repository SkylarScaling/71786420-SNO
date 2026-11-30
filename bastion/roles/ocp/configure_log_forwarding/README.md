# configure_log_forwarding

Installs the Cluster Logging operator and a `ClusterLogForwarder` sending
application/infrastructure/audit logs to an external SIEM/audit endpoint, and
(by default) a second, parallel output to the in-cluster LokiStack.

## Dual-output behavior

The `ClusterLogForwarder` this role creates fans the same
application/infrastructure/audit logs out to **two** independent outputs/pipelines:
- `siem-output` / `forward-to-siem`: only created when `log_forward_endpoint` is set,
  using `log_forward_type` (`syslog` also sets `rfc: log_forward_syslog_rfc`,
  default `RFC5424`). **This is a placeholder output, not a production-ready
  integration**: the real external SIEM target and its auth model (token vs. mTLS)
  haven't been finalized with the customer. Don't treat this as a finished feature
  until that's confirmed against a real target.
- `lokistack-output` / `forward-to-lokistack`: a `type: lokiStack` output targeting
  the LokiStack CR created by `roles/ocp/configure_lokistack`, authenticating via a
  ServiceAccount token (the `lokiStack` output type talks to the LokiStack's gateway
  directly by CR reference, so no Service hostname is needed here — unlike
  `configure_grafana`'s Loki datasource, which does need one). Trusts the gateway's
  TLS cert via `openshift-service-ca.crt`, same pattern as `configure_lokistack`'s S3
  TLS fix.

Set `loki_output_enabled: false` to disable the Loki output and keep only the SIEM
forward (e.g. an environment that doesn't deploy `configure_lokistack` at all).

**Hard dependency**: when `loki_output_enabled` is true (the default), this role
requires `roles/ocp/configure_lokistack` to have already created the LokiStack CR
named `loki_lokistack_name` (default `{{ cluster_name }}-loki`) in `loki_namespace`
(default `openshift-logging`) — both values must match `configure_lokistack`'s
defaults of the same name.

## Confirmed-live fixes

- **`log-collector` RBAC**: this role now creates the `log-collector` ServiceAccount
  referenced by `spec.serviceAccount.name`, bound via `ClusterRoleBinding` to the
  built-in `collect-application-logs`/`collect-infrastructure-logs`/
  `collect-audit-logs` ClusterRoles plus `logging-collector-logs-writer` (needed for
  the `lokiStack` output's write access to the gateway) — confirmed live: without
  this, nothing existed to grant the collector pods permission to read/forward logs.
- **SIEM output gating**: `siem-output`/`forward-to-siem` are now only emitted when
  `log_forward_endpoint` is non-empty, rather than always creating a SIEM output
  pointed at an empty URL — needed for environments running LokiStack-only.
- **Namespace monitoring label**: `openshift.io/cluster-monitoring: "true"` added to
  the `openshift-logging` namespace, same reasoning as `configure_grafana`'s
  Prometheus-reader dependency on platform metrics being scraped from this namespace.

## Not yet included

- Retention policy / local log rotation — this role only covers forwarding, not
  in-cluster retention sizing (see `roles/ocp/configure_lokistack`'s README for how
  LokiStack's own retention is configured).
