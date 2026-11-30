# configure_onprem_quay

Deploys a **lightweight, non-HA** on-cluster Quay registry for application
workloads — the long-term registry referenced in
[`docs/architectural-decisions.md`](../../../docs/architectural-decisions.md#2-disconnected-content-mirroring),
distinct from the temporary bootstrap Quay (`mirror-registry`, via
`roles/common/deploy_mirror_registry`) used to stage install-time content.

Non-HA is deliberate, not a gap: there's no availability requirement at this scale,
and keeping Quay's footprint small matters more than registry redundancy on a true
SNO. `quay_replicas: 1` (default) is set via the `quay` component's `overrides.replicas`
field on the `QuayRegistry` CR (see below) — bump it if that priority ever changes.

Backs Quay's registry storage with an object bucket from the `openshift-storage`
NooBaa instance `roles/ocp/configure_mcg` provisions — this role must run after it.

## What's deliberately turned off to keep this lightweight

- `clair: managed: false` — vulnerability scanning brings its own Postgres-backed
  service; real weight for no stated requirement at this scale. Flip to `true` if
  image scanning becomes a requirement later.
- `mirror: managed: false` — Quay's own built-in repo-mirroring worker is unused;
  this repo's content flow is `oc-mirror`, not Quay's mirroring feature.
- `horizontalpodautoscaler: managed: false` — no autoscaling.
- Replica count is set directly on the `quay` component's `overrides.replicas` field
  on the `QuayRegistry` CR (`quay_replicas`, default `1`) — **confirmed live: don't
  scale the generated Deployment manually** (e.g. via `kubernetes.core.k8s_scale`).
  The Quay Operator reconciles `quay-app` continuously and overwrites any manual
  scale on its next pass; `overrides.replicas` is the only change that sticks.
- **Kept as the operator's own managed, single-instance Postgres+Redis** for Quay's
  metadata/build-log DB, rather than sharing any database the application stack
  brings with it — deliberately not coupling Quay's availability to the
  application's own database, even though sharing would save a bit more footprint.
  Revisit if resource pressure becomes a real constraint.

## Operator and app readiness checks

Both readiness checks use label selectors rather than predictable names — **confirmed
live**, since the Quay Operator's own Deployment name embeds a patch version
(`quay-operator.v3.13.11`, etc.) that shifts on every operator update, and the
`quay-app` Deployment's generated name includes the QuayRegistry name:

- Operator Deployment: `operators.coreos.com/quay-operator.openshift-quay` (OLM's own
  generated label, not a hardcoded versioned name).
- App Deployment: `quay-component=quay` (not `quay-component=quay-app` — confirmed
  against a live install; the `-app` suffix doesn't appear in the actual label).
