# sno_upgrade

## tl;dr

Drives a `ClusterVersion` upgrade to whatever `openshift_version` is currently set to
in `staging/inventory/inventory.yaml`, and waits for completion. Single source of the
upgrade target, same pattern as `operator_catalog` — bump `openshift_version`,
re-mirror, then run this role. Requires `sno_upgrade_confirm: true` (`-e`).

### To use this correctly:

1. Bump `openshift_version` in `staging/inventory/inventory.yaml` to the upgrade
   target.
2. Re-run `staging/playbooks/stage-and-package.yaml` — mirrors the new release
   (and resolves its exact image digest, see "Resolving the release image digest"
   below) and copy/rsync the refreshed bundle to the bastion.
3. Re-run `bastion/playbooks/mirror-refresh.yaml` — unpacks the bundle (which also
   refreshes `openshift_version` on the bastion itself) and pushes the new release
   content into the bastion's mirror registry.
4. Take an OADP backup (`bastion/playbooks/trigger-backup.yaml`) — see "Rollback"
   below for why this, not an in-place rollback, is the recovery path if the upgrade
   goes wrong.
5. Run `bastion/playbooks/upgrade-sno.yaml -e sno_upgrade_confirm=true`, plus
   `-e sno_upgrade_ack_keys=[...]` if the target version's release notes call for one
   or more admin-acks.

## Full Details:

## Variables

- `sno_upgrade_confirm` (required, `-e`): refuses to run otherwise.
- `sno_upgrade_channel` (default `stable-<openshift_version's x.y>`): override only
  for a non-default channel (`fast-`/`eus-`).
- `sno_upgrade_ack_keys` (default `[]`): admin-ack ConfigMap keys the target version's
  release notes call for, e.g. `["4.17-kube-1.31-api-removals-in-4.18"]` — a list,
  since a multi-minor jump can require acknowledging more than one gate at once.
- `sno_upgrade_force` (default `false`): bypasses `ClusterVersion`'s own guardrails
  (`Upgradeable=False` conditions, `PreconditionChecks`) — unrelated to the
  disconnected-graph problem below (the mirrored digest already solves that). Only
  set `true` once you've read exactly what precondition it's skipping and confirmed
  it's safe to skip.
- `sno_upgrade_target_image`: overrides the `release-image.txt` digest lookup — see
  "Resolving the release image digest" below for when this is needed.
- `sno_upgrade_prune_images` (default `false`): runs `oc adm prune images --confirm`
  after the upgrade completes. Only useful if the cluster's integrated image registry
  is enabled — see "Image pruning" below before turning it on.

## Image pruning

`oc adm prune images` only prunes images stored in the cluster's **integrated image
registry**, and only works with a token login (a cert-based kubeconfig fails with a
missing-token error). On bare metal that registry is `managementState: Removed` by
default and nothing in this repo enables it, so there is nothing for the command to
prune: it fails with `unable to find the remote registry host: no managed image
found`, even with a token. That is why the step is now off by default.

It also never touched the two places that actually consume disk here:
- **The bastion's mirror registry** (`deploy_mirror_registry`): every re-mirror adds
  new release/operator content and nothing removes superseded content. Pruning it
  needs oc-mirror v2's delete workflow — see `roles/common/prune_mirror_registry` and
  `bastion/playbooks/prune-mirror-registry.yaml`, run after the upgrade completes.
- **The SNO node's own image store**: reclaimed by kubelet image garbage collection,
  not by this role.

There is no staging registry: staging mirrors to disk only (`oc_mirror_workspace`),
so its disk is reclaimed by clearing that workspace, not by a registry prune.

## Resolving the release image digest

**Confirmed live gap, now fixed**: this cluster is fully disconnected on both
providers — it has no route to `api.openshift.com`, so `ClusterVersion`'s own update
graph (`status.availableUpdates`/`conditionalUpdates`) never populates
(`RetrievedUpdates` stays `False`). Patching `spec.desiredUpdate.version` alone (what
this role originally did) depends on the CVO resolving that version string to an
image via the same graph data — which never exists here, so the upgrade would never
actually start. The fix: `staging/roles/common/stage_mirror_content` queries the
*public* update graph directly from staging (which has real internet access) —
`https://api.openshift.com/api/upgrades_info/v1/graph?channel=stable-<x.y>&arch=amd64`
— for the exact release image digest matching `openshift_version`, and records
`<version> <digest-pullspec>` to `{{ mirror_installers_dir }}/release-image.txt`,
which travels to the bastion in the same bundle as every other install-time binary.
This role reads that file and sets `spec.desiredUpdate.image` directly, bypassing the
graph-resolution problem entirely — the digest pullspec is self-describing, no lookup
needed on the cluster's side.

**Known gap**: a version too new to have reached the public `stable-<x.y>` channel yet
(day-1 of a release, including the initial OCP 4→5 jump) won't be found by that
lookup — `stage_mirror_content` fails fast rather than silently mirroring the wrong
thing. If this happens, resolve the digest manually (e.g. `oc adm release info
quay.io/openshift-release-dev/ocp-release:<version>-x86_64` from a host with internet
access and the pull secret) and set `sno_upgrade_target_image` directly to skip the
`release-image.txt` lookup for that one run.

## Multi-hop upgrades (including the OCP 4→5 jump)

Red Hat's supported upgrade graph sometimes requires landing on a specific z-stream
before a channel/major-version jump is available (e.g. the last z-stream of the final
4.y release before `stable-5.0` exists as a valid next hop). Treat each hop as a
separate, full run of the steps above (bump `openshift_version`, re-mirror, back up,
run this role) — don't try to skip straight to the final target in one
`desiredUpdate` if the graph doesn't support it. Confirm the exact required hop
sequence against the target version's release notes at the time of the upgrade.

## Known gap: on-cluster Quay (application images) has no pruning here

The optional pruning step above only covers the cluster's own integrated image
registry (disabled by default on bare metal). It does **not**
touch `roles/ocp/configure_onprem_quay`'s long-term, post-install registry, which
serves application images and has no garbage-collection/tag-expiration policy
configured anywhere in that role today. Confirm an actual retention policy with the
customer (Quay's time-machine/tag-expiration settings are namespace-level, not a
one-shot prune command) before relying on that registry not filling the same RAID5
pool over time — not fixed here, flagged as a gap.

## Upgrading operators

Not this role's job — operator channel bumps go through the same single-source
`operator_catalog` pattern (`staging/inventory/inventory.yaml`) as the initial
install, not a `ClusterVersion`-style upgrade trigger. See
`docs/cluster-upgrades.md` for the exact steps.

## Rollback

SNO has no second control-plane node to fail over to, so "rollback" in practice means
restoring from the OADP backup taken immediately before the upgrade
(`configure_oadp_backup`/`trigger-backup.yaml`), not an in-place `oc adm upgrade`
rollback. This is the single biggest difference from a multi-node upgrade strategy —
always take that backup before running this role.
