# configure_metallb

## tl;dr

Installs the MetalLB operator and creates a `MetalLB` CR, an `IPAddressPool`, and an
`L2Advertisement` so that non-HTTP(S) TCP middleware services can be exposed via
`type: LoadBalancer` Kubernetes Services.

### To use this correctly:

- Set `metallb_address_pool` in `staging/inventory/inventory.yaml` — there's no
  default, and the role fails fast without it.

## Full Details:

## Why this is needed on a single-node, disconnected cluster

The default OCP Ingress Controller already handles HTTP(S) traffic to applications
without any VIP — true single-node doesn't need one for API/Ingress. MetalLB exists
here purely to give middleware services that speak raw TCP (not HTTP) a routable
external IP, since Routes/Ingress can't front non-HTTP(S) protocols. Today
`configure_redis`'s optional `redis_expose_external` is the only `Service` of `type:
LoadBalancer` this repo itself creates — the application team's own stack (RabbitMQ,
Postgres, Keycloak) is free to create its own `LoadBalancer` Services against the
same `IPAddressPool` if it needs this, outside this repo's control. This role only
provides the LoadBalancer IP infrastructure, not the Services that consume it.

Layer 2 mode (`L2Advertisement`) is used rather than BGP — appropriate for a
single-switch, single-node bare-metal environment with no routing peer to speak BGP to.

## Variables

| Variable                | Default           | Notes |
|--------------------------|-------------------|-------|
| `metallb_channel`        | `"{{ operator_catalog.metallb.channel }}"` | Single source is `operator_catalog.metallb.channel` in `staging/inventory/inventory.yaml`, shared with `stage_mirror_content`'s mirrored pin. |
| `metallb_namespace`      | `metallb-system`  | Namespace for operator + CRs. |
| `metallb_address_pool`   | *(none — required)* | Customer-provided IP range from their network team. **Not defaulted** — same precedence reason as `base_domain` in `staging/inventory/inventory.yaml`: a real inventory override must win, so no generic value is set here. Must be set in `staging/inventory/inventory.yaml`'s `vars` block. Accepts a CIDR (e.g. `"192.168.1.240/28"`), an explicit range string (e.g. `"192.168.1.240-192.168.1.250"`), or a YAML list of either form — the role wraps a single string in a list automatically when templating `IPAddressPool.spec.addresses`. |

The role fails fast with a clear message if `metallb_address_pool` is undefined or
empty, same guard style as `roles/ocp/simulate_node_failure`.

## OperatorGroup uses AllNamespaces (`spec: {}`), not `targetNamespaces`

The MetalLB operator's CSV doesn't support the `OwnNamespace` InstallMode — an
earlier version of this role's `OperatorGroup` set
`targetNamespaces: [metallb_namespace]` (targeting its own namespace), which OLM
rejected with `OwnNamespace InstallModeType not supported`. Confirmed live.

## Known gaps

- Only a single `IPAddressPool`/`L2Advertisement` pair is created (`middleware-pool`).
  If multiple LoadBalancer consumers later need separation (e.g. distinct pools per
  service), extend this role to accept a list of pools instead of one flat
  `metallb_address_pool`.
