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

Deploys into `quay_namespace` (default `quay-enterprise` — this customer's own
standing namespace convention for Quay; override per-environment in
`staging/inventory/inventory.yaml` if a future environment needs something else).

## Storage downloads

**Confirmed live**: `FEATURE_PROXY_STORAGE: true` is set so image-pull clients
download blobs through Quay itself instead of following redirects straight to the
internal NooBaa S3 service — without it, pulls failed with HTTP 502s because NGINX's
storage-proxy resolver couldn't resolve the short `*.svc` hostname at all (pod DNS
search-domain expansion doesn't apply there). The `hostname` field is explicitly
expanded to the fully-qualified `*.svc.cluster.local` form for the same reason.
`storage_path: /datastorage/registry` is also required — Quay's `RadosGWStorage`
driver fails to initialize without it (`TypeError: RadosGWStorage.__init__() missing
1 required positional argument: 'storage_path'`, confirmed live).

Re-running this role updates the existing config bundle Secret; the Quay Operator
reconciles the change and rolls out the application pods on its own.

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

## Image retention

Without a retention policy this registry only grows, since application teams push new
tags on every deploy. This role sets Quay's registry-wide auto-prune
(`FEATURE_AUTO_PRUNE` + `DEFAULT_NAMESPACE_AUTOPRUNE_POLICY`) in the config bundle.
Recommended default, change it to suit:

- `quay_auto_prune_enabled` (default `true`): `false` removes the policy entirely.
- `quay_auto_prune_method` (default `number_of_tags`): keeps the newest N tags per
  repository. Or `creation_date`: deletes tags older than a span.
- `quay_auto_prune_value` (default `3`): the tag count, or e.g. `"90d"` for
  `creation_date`.

Things to tell the application team:
- **A pruned tag can no longer be pulled by name.** A pod pinned to an old tag fails
  with `ImagePullBackOff` on its next reschedule/restart once that tag falls outside
  the policy. The count is of *tags*, not releases — if their pipeline pushes several
  tags per release (version, git SHA, `latest`), 3 may only be one or two releases, so
  raise it. Size it to how far back they'd roll back; releases are infrequent here, so
  a small number already spans a long time.
- Pruned tags go into Quay's time machine and are only freed after garbage
  collection, so disk space returns after Quay's tag-expiration window, not
  immediately. Not yet verified against a live install.
- Per Red Hat's docs the policy applies to new and existing organizations; confirm with
  an existing org after the first run. Finer control (per-org/repo policies, tag
  patterns) is available through Quay's `autoprunepolicy` API and isn't automated here.
- This is separate from the bastion's install-time mirror registry, which is cleaned
  up by `roles/common/prune_mirror_registry`.
- Ask the customer for their real retention requirement and set the vars in
  `staging/inventory/inventory.yaml`.

## Trusting the mirror registry and Quay Ingress CAs for image pulls

`route`/`tls` are both operator-managed (see `quayregistry.yaml.j2`), so Quay's
externally-reachable hostname serves a cert signed by the cluster's default Ingress
Controller CA, not a well-known public CA. Without explicitly trusting that CA,
`podman`/`crio` image pulls against Quay's Route hostname fail certificate
validation. There was no code for this anywhere in the repo; the previous workaround
was a one-off `oc patch image.config.openshift.io` run by hand.

This role reads the Ingress CA from the `default-ingress-cert` ConfigMap in
`openshift-config-managed` (the standard, documented source — no need to extract the
router's TLS Secret directly), writes it into a ConfigMap in `openshift-config` keyed
by Quay's actual Route hostname (read from the Route's own `status.ingress`, not
guessed), and points `image.config.openshift.io/cluster`'s
`spec.additionalTrustedCA.name` at it.

**That same ConfigMap also carries the bastion's own bootstrap mirror registry's CA**
(`roles/common/deploy_mirror_registry`), keyed by `mirror_registry_quay_hostname`
(port encoded as `..` instead of `:`, since ConfigMap data keys can't contain a
colon). **Confirmed live**: Jinja expressions used as ConfigMap data keys directly
inside a `kubernetes.core.k8s` `definition:` dict are not rendered — they reach the
API literally, producing invalid-key errors. Fixed by building the two-key dict via a
`set_fact` (`quay_trusted_ca_data`) first, then passing `data: "{{
quay_trusted_ca_data }}"` — the keys are Jinja-evaluated on the Ansible side before
the module ever sees them. **Caveat**: `additionalTrustedCA` takes
exactly one ConfigMap reference total — this is why both CAs are written into the
*same* ConfigMap here rather than one patch per CA, which would silently replace
whichever one isn't in the most recent patch. Confirmed live: an earlier version of
this role only wrote Quay's own CA here, silently dropping the mirror registry's CA
reference (image pulls against the mirror registry stopped being trusted via this CR,
even though node-level OS trust via `additionalTrustBundle`/`generate_install_config`
was unaffected) — if a third role ever needs to trust a fourth CA, add its hostname
key to this same ConfigMap too, don't add a second `additionalTrustedCA` patch
anywhere in the repo.

`Image` is a CRD-backed aggregated-API type, which doesn't support `merge_type:
strategic-merge` — confirmed live (customer hit a 415 Unsupported Media Type) — so
this patch uses `merge_type: merge` (RFC 7386) instead.

## ConsoleLink

A `ConsoleLink` (`<cluster_name>-quay`) is added to the OCP console's application
menu, under `console_link_section` (default `SNO Platform Tools` — same section name
`configure_grafana`'s own ConsoleLink uses), pointing at Quay's Route hostname (read
from `quay_route`, already fetched for the Ingress-CA trust task above — no separate
lookup needed).

## Operator and app readiness checks

Both readiness checks use label selectors rather than predictable names — **confirmed
live**, since the Quay Operator's own Deployment name embeds a patch version
(`quay-operator.v3.13.11`, etc.) that shifts on every operator update, and the
`quay-app` Deployment's generated name includes the QuayRegistry name:

- Operator Deployment: `operators.coreos.com/quay-operator.{{ quay_namespace }}`
  (OLM's own generated label, not a hardcoded versioned name — namespace-dependent,
  so it's templated rather than assumed).
- App Deployment: `quay-component=quay` (not `quay-component=quay-app` — confirmed
  against a live install; the `-app` suffix doesn't appear in the actual label).
- Route: `quay-component=quay-app-route` — confirmed live that `quay-component=quay`
  alone matches multiple Quay-managed resources, not just the Route.

## Upgrading the Quay operator

Quay supports upgrading **one minor channel at a time** (3.13 -> 3.14 -> 3.15 ...);
OLM has no upgrade path across a skipped minor, so a Subscription pointed straight at a
later channel just sits on the installed version with no error.

To upgrade across several minors, in `staging/inventory/inventory.yaml`:

```yaml
operator_catalog:
  quay:
    channel: stable-3.18                 # final target
    upgrade_path: [stable-3.14, stable-3.15, stable-3.16, stable-3.17]
```

Then re-run `stage-and-package.yaml` (mirrors every listed channel), copy the bundle over
and run `mirror-refresh.yaml`. On the bastion `upgrade_operator_channels` applies each
channel in turn and, before moving on, waits for the Subscription's installed CSV to reach
that minor, the CSV to be `Succeeded`, and the `QuayRegistry` to report that version and
`Available`. It
resumes from the installed minor, so re-running after a failure is safe. If
`upgrade_path` is missing a minor, the role fails up front and lists the missing channels.

Unverified against a live cluster: that each channel's head bundle is reachable from the
previous one with only channel heads mirrored, and the `QuayRegistry` `status.currentVersion`
field the per-hop wait reads. If a hop times out, the failure message gives the
Subscription's installed/current CSV.

Recovering a cluster whose Subscription was pointed straight at a far channel: set
`upgrade_path` as above (the installed minor is detected from the CSV), then run the
three steps. If the Subscription isn't moving, check:
- `oc get packagemanifest quay-operator -o jsonpath='{.status.channels[*].name}'` — a
  missing channel means the catalog pod is stale or that channel wasn't mirrored.
- `oc get subscription quay-operator -n quay-enterprise -o yaml` — `status.conditions`.
