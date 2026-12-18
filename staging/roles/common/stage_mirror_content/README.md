# stage_mirror_content

## tl;dr

Mirrors OpenShift release + operator content (via `oc-mirror --v2`, "mirror to
disk") and downloads the install-time binary tarballs, on the internet-connected
staging host — the first step of the disconnected mirroring pattern.

### To use this correctly:

- `oc_mirror_operator_packages` is built from `operator_catalog`/`odf_sub_packages`
  in `staging/inventory/inventory.yaml` — edit the channel/catalog there, not this
  role's `defaults/main.yaml`; it's the single source shared with the matching
  `roles/ocp/configure_*` role's own `*_channel`/`*_catalog_source` default (see
  "Operator packages mirrored" below).
- A nonzero `oc-mirror` exit code alone doesn't mean the run failed — see "Known
  `oc-mirror --v2` defect: exit code alone isn't a reliable success/failure signal"
  below before assuming a failed play means a failed mirror.
- `bastion_rpm_sync_method`/`bastion_packages`/`bastion_required_repos` live in
  `sync_bastion_rpms` now, not here — see "Bastion RPMs" below.
- `ocp_mirror_url` derives its `openshift-v<major>` path segment from
  `openshift_version` itself, not a hardcoded `v4` — this needs no edit when the
  customer's production deployment moves to OCP 5.0.
- Mirroring many operators at once needs proportionally more disk headroom than
  mirroring a few — `oc_mirror_operator_batch_size` caps how many are mirrored per
  `oc-mirror` invocation to keep any one run's peak footprint bounded. See "Batched
  mirroring" below before raising it.

## Full Details:

First step of the disconnected mirroring pattern (see
[`docs/architectural-decisions.md`](../../../docs/architectural-decisions.md#2-disconnected-content-mirroring)):
runs directly on staging (`hosts: localhost` — this automation is executed directly
on the internet-connected staging host) and uses the `oc-mirror` binary (downloaded
here into `{{ bin_dir }}`) in "mirror to disk" mode to produce a self-contained
archive under `{{ oc_mirror_workspace }}/archive` — no registry needs to run on this
host.

Also downloads the raw `oc-mirror`, `mirror-registry`, `openshift-install`, `oc`,
`helm`, and `rclone` tarballs under `{{ mirror_installers_dir }}` (not just
extracting `oc-mirror` into `{{ bin_dir }}` for its own use) — the bastion has no
internet route at all, so it can't fetch any of these itself;
`package_bastion_bundle`/`unpack_bastion_bundle` carry them over inside the bundle
the same way they carry the content archive, and `deploy_mirror_registry` unarchives
`oc-mirror`/`mirror-registry` from that bundled copy. `helm` isn't used by any role
in this repo — it's staged purely so the application teams have it available as a
day-2 tool once the bastion has no other way to fetch it. `rclone` **is** used by
this repo's own `export_backup_from_noobaa`/`push_backup_to_internal_target` —
confirmed live gap, those two roles used to download it directly on the bastion,
which doesn't have an internet route either (see `unpack_bastion_bundle`'s README
for where both land). See `docs/architectural-decisions.md` #1.

Runs with `--v2`: `oc-mirror --v1` is deprecated (every v1 run printed its own
warning: "oc-mirror v1 is deprecated ... will be removed in a future release") and,
on a real run against OpenShift 4.22, its mirrored content failed release-image
signature verification on the node (`Source image rejected: A signature was required,
but no signature exists`) — v1 predates the OCI sigstore-attachment model the
installer now expects to find on the mirror. `imageset-config.yaml.j2` is the
`v2alpha1` `ImageSetConfiguration` schema, which drops v1's `storageConfig` block
(v2 tracks state in a `--cache-dir` instead of a local metadata path) but otherwise
keeps the same two-phase "mirror to disk" → "disk to mirror" split this whole pattern
is built around (`docs/architectural-decisions.md` #2) — v2 supports that split just
as well as v1 did, via `--workspace`/`file://` output and a later `--from file://...`
push, so switching tools didn't require redesigning the overall pipeline. It did
require two smaller changes, both already made: `imageset-config.yaml.j2` is rendered
directly into `{{ oc_mirror_workspace }}/archive/` (not the workspace root) so it
rides along automatically when `package_bastion_bundle/unpack_bastion_bundle` syncs the archive, since v2's
"disk to mirror" push needs `--config` again (v1's `--from` alone was enough because
the archive was fully self-describing); and `roles/common/deploy_mirror_registry`'s
push step passes its own `--cache-dir` too. Whether v2 actually resolves the
signature-verification failure isn't independently confirmed yet — verify against the
next real bootstrap run; if it doesn't, the gap is in RHCOS's `/etc/containers/
policy.json` expectations, not this role.

## Known `oc-mirror --v2` defect: exit code alone isn't a reliable success/failure signal

Confirmed live: a run that actually succeeded (logs showed `info: Mirroring
completed...` and the archive was usable) still had the Ansible task fail outright,
because `oc-mirror --v2` returned a nonzero exit code anyway — matches Red Hat's own
documented behavior (KB 7062641, OCPBUGS-49880): a late-stage step (e.g. catalog
rendering/cleanup, which runs *after* the actual image mirroring completes) can
return nonzero even though mirroring itself succeeded. Red Hat's guidance is
explicit: don't rely on the exit status in automated workflows — check the generated
`mirroring_errors_*.txt` file instead.

`tasks/main.yaml`'s failure handling reflects this: a nonzero `rc` by itself only
triggers a search for `mirroring_errors_*.txt` under `{{ oc_mirror_workspace
}}/archive/working-dir/`. If none exists (or it's empty), this is logged as a
warning and the play continues — the archive-gap scan further down is the real
correctness check for whether the mirror is actually usable. The play only hard-fails
if that file exists with real content. Previously, any nonzero `rc` failed the play
immediately, which — per the bug above — could abort a run that had actually
succeeded, before the archive-gap scan/self-heal retry ever got a chance to run.

## Known `oc-mirror --v2` defect: multi-catalog mirror-to-disk can drop a tag's blob

> **Update 2026-12-16:** the in-place self-heal retry described below is now opt-in
> (`oc_mirror_self_heal_retry`, default `false`). A real run replaced a complete
> 409 GB archive with a 57 GB incremental one when the retry fired, because
> oc-mirror rewrites the tars on every run. Gap repos are carried by the cache
> handoff instead, which reads the cache directly. If you enable the retry, the
> existing tars are set aside first and the retry's tar is kept as the last part.

Confirmed against a real run: with `oc_mirror_operator_packages` split across three
operator catalogs (redhat/community/certified, per `defaults/main.yaml`), one
mirror-to-disk invocation left `certified-operator-index`'s `v4.22` tag in the
archive's internal docker-registry storage pointing at a manifest digest whose blob
was never actually written — `deploy_mirror_registry`'s later "disk to mirror" push
failed with `reading manifest v4.22 in 127.0.0.1:55000/redhat/certified-operator-index:
manifest unknown` even against a freshly-synced, uncontaminated archive (ruled out via
`tar -tvf mirror_000001.tar`: the tag/revision link files existed, the blob file under
`docker/registry/v2/blobs/sha256/...` did not). Mirroring the certified catalog alone
with the same `--cache-dir` produced a complete, correct blob; re-running the full
three-catalog mirror-to-disk against that now-warmed cache then also produced a
correct blob, and the push succeeded — strongly suggesting a commit/race defect in how
`oc-mirror --v2` finalizes the last-processed catalog's rebuilt tag when multiple
catalogs are mirrored in one invocation, not anything specific to this repo's config
or pipeline. If this recurs: re-run this role (`stage_mirror_content`) rather than
suspecting `package_bastion_bundle/unpack_bastion_bundle` or `deploy_mirror_registry` — both were verified
innocent by testing against a fully-cleared, freshly-synced bastion first.

**Confirmed again 2026-11-16, far more broadly**, against a real customer run with a
much larger custom `oc_mirror_operator_packages` override (several extra catalogs,
many extra package/version pins, including nine separately-pinned `quay-operator`
versions) — dozens of unrelated operator repos (`odf4/*`, `quay/*`,
`cluster-observability-operator/*`, etc.) hit the same "manifest unknown" pattern in
one run, not just one tag in one catalog. A larger/more complex operator catalog list
appears to increase how *often* this defect surfaces, not just which repo(s) it
picks — this is the same defect as above, at scale, not a new one.

Rather than leaving this as a manual "if this recurs, re-run the role" instruction,
`tasks/main.yaml` now automates the detection and the known recovery:
`files/scan_archive_gaps.py` walks every repo in the cache (not a fixed list) right
after the mirror-to-disk run and reports any whose manifests reference blobs the
exported archive doesn't actually carry; if it finds any, this role re-runs
`oc-mirror` once in place against the same, already-populated cache (the same
self-heal that worked manually above) and re-scans. Whatever's still missing after
that — expected to be rare — is still worth capturing automatically even though the
retry mostly subsumes the original workaround below: `files/build_cache_handoff.py`
takes whatever repo list the final scan reports (unioned with `release_cache_repo_names`,
see below) and hardlinks each one's minimal referenced blob subset into
`release_cache_handoff_dir`, the same mechanism `package_bastion_bundle`/
`unpack_bastion_bundle` already carry to the bastion. If a repo's blob was never
written to this host's cache at all (truly unrecoverable — upstream
`registry.redhat.io`/`quay.io` unavailability during the mirror, not a commit race),
`build_cache_handoff.py` reports that explicitly and `tasks/main.yaml` fails the
staging run with the specific repo/digest list, rather than letting the gap surface
hours later as an opaque `manifest unknown` on the bastion.

### Why the self-heal retry isn't actually automation-specific

A customer's manual, unscripted `oc-mirror` run against the same environment "didn't
seem to fail" — worth being precise about what that does and doesn't rule out. The
underlying commit/race defect this retry exists for doesn't surface as an `oc-mirror`
error at mirror-to-disk time, from either a manual or an automated run — it's a
silent gap in the exported archive's blob content. The *only* reason this role
"fails" (triggers the retry) where a manual run wouldn't is that `scan_archive_gaps.py`
is the only thing actually looking for it; a manual run has no equivalent check, so
the same gap in a manually-produced archive would stay invisible until a much later
`deploy_mirror_registry` disk-to-mirror push hit `manifest unknown` on it — which is
exactly the original failure mode this whole mechanism was built to catch earlier.
This is a detection difference, not necessarily a behavior difference: if the manual
run used the *same* `imageset-config.yaml` (same catalogs, same package/version
pins) against a *comparably cold* cache, there's no reason to expect oc-mirror itself
behaves any differently when invoked by Ansible vs. by hand — the defect is in
`oc-mirror` itself, not in how this role shells out to it.

If it's worth confirming directly: run `deploy_mirror_registry`'s disk-to-mirror push
against the customer's manually-produced archive and see whether it also hits
`manifest unknown` on the same handful of repos. If it does, that confirms the gap
was present in the manual run too, just never surfaced. If it doesn't, the next thing
to compare is whether the manual test actually used the full, current
`oc_mirror_operator_packages` list (nine pinned `quay-operator` versions across three
catalogs) — a smaller/older manual test wouldn't be an apples-to-apples comparison.

Raising `oc_mirror_job_timeout` (see below) only prevents the retry's own async job
from being killed before it finishes — it doesn't make the retry fire less often.
Actually reducing how often the retry is needed would mean addressing the oc-mirror
defect's own trigger more directly (e.g. mirroring each catalog in its own `oc-mirror`
invocation instead of one combined multi-catalog run, since the defect is specifically
in how v2 finalizes the *last-processed* catalog's tag when several are mirrored
together) — not yet attempted; flagged here as a possible follow-up, not implemented.

## Known `oc-mirror --v2` defect: release-content manifests never make it into the archive at all

Confirmed against a real run, and reproduced two more ways to rule out transfer
corruption or stale bastion-side state: `deploy_mirror_registry`'s disk-to-mirror
push failed with `manifest unknown` on the very first `openshift/release`
per-component image (e.g. `openshift/release:4.22.17-x86_64-cluster-kube-apiserver-operator`),
even against a freshly-synced archive and a freshly-unpacked bastion. A same-host,
no-transfer reproduction (mirror-to-disk and disk-to-mirror both run from the exact
same archive, same machine, no bundle/rsync step in between at all) failed
identically, ruling out `package_bastion_bundle`/`unpack_bastion_bundle`. Direct `tar
tvf` inspection of the archive confirmed the root cause: the tag/revision "link"
pointer files for every `openshift/release` component tag are present, but the
actual manifest/config/layer blob content those links point at is simply never
written into the exported `mirror_NNNNNN.tar` in the first place — a different,
100%-reproducible defect from the intermittent one above. Operator bundle content IS
fully archived; this gap is specific to `openshift/release`'s synthetic
per-component tags.

Unlike the intermittent multi-catalog defect above, this one is 100% reproducible
every run (not just occasionally) — `release_cache_repo_names` (role default:
`[release, release-images]`) is always included in the cache handoff `tasks/main.yaml`
builds (see the "Known oc-mirror --v2 defect: multi-catalog..." section above for the
scan/retry/handoff mechanism this now shares), regardless of what the archive-gap
scan itself finds on any given run — this gap is never left to the scan's
discretion. If a third `manifest unknown` ever surfaces against another synthetic
`openshift/*` repo on every run (not just occasionally, the way the multi-catalog
defect is), add its name to `release_cache_repo_names` in `defaults/main.yaml` too —
nothing here enumerates oc-mirror's own synthetic repos up front, so this list is
"confirmed 100%-reproducible gaps found so far," not a closed set.

**A second, separate repo has the identical defect: `openshift/release-images`.**
Confirmed live on a real customer run, after the `openshift/release` fix above was
already in place: 188/192 release-component images mirrored successfully, but the
release *payload* image itself (`openshift/release-images:4.22.20-x86_64`, what
`ocp-release` actually resolves to) still failed with the same `manifest unknown` —
the handoff only ever scanned `openshift/release` at the time.

## Platform release pinning

`imageset-config.yaml.j2`'s `mirror.platform.channels` entry pins both `minVersion`
and `maxVersion` to `openshift_version` exactly. Without this, `oc-mirror` mirrors
whatever the *latest* release in that channel happens to be at mirror time — which
silently drifts out of sync with `openshift_version` (the version this role itself downloads `openshift-install`/`oc` for).
Confirmed against a real run: the channel had moved to `4.22.18` while
`openshift_version` stayed pinned at `4.22.17`, and the resulting digest mismatch made
every release-image pull on the master fail with `manifest unknown` against the
mirror — which manifested as bootstrapping timing out after 45 minutes, not a clear
version-mismatch error. Bump `openshift_version` deliberately when you want a newer
release; don't let the channel pick it implicitly.

## Operator packages mirrored

`oc_mirror_operator_packages` (`defaults/main.yaml`) is built at render time from
`operator_catalog`/`odf_sub_packages` in `staging/inventory/inventory.yaml` — the
full set this repo's feature roles install: LVM Storage, OADP, cluster logging, the
ODF operator in standalone MCG mode, Loki/Grafana, OpenTelemetry/Tempo, MetalLB, and
Quay. Override `operator_catalog`'s entries in `staging/inventory/inventory.yaml` to
change a channel/catalog, or `odf_sub_packages` to change ODF's sub-package list —
never add a literal channel back into this role's own `defaults/main.yaml`.

`oc_mirror_additional_images` (also in `defaults/main.yaml`) is a plain list of
non-operator image references mirrored alongside the operator catalogs — rendered
into `imageset-config.yaml`'s `additionalImages` list verbatim. Use this for images a
feature role pulls directly (not via an operator Subscription/bundle) that
`oc-mirror`'s operator-catalog mirroring wouldn't otherwise catch.

`oc_mirror_operator_packages` also carries a final block of 6 operators
(`cluster-observability-operator`, `openshift-custom-metrics-autoscaler-operator`,
`kubernetes-nmstate-operator`, `cincinnati-operator`, `local-storage-operator`,
`nginx-gateway-fabric`) mirrored purely for the application teams' own OLM use — none
of this repo's `roles/ocp/configure_*` roles install or consume them, but as of
2026-12-15 they're still sourced from `operator_catalog` the same way as every other
operator here, for one single edit location. `nginx-gateway-fabric` also pins
`catalog: certified` in `operator_catalog` since it isn't in `redhat-operators`.

**Every package here must pin an explicit `channel`**, never rely on omitting it to
mean "default channel only": see `defaults/main.yaml`'s comment above this block for
the confirmed oc-mirror v2 behavior that bug relied on incorrectly. Prefer a real
version-specific channel over a bare `stable`/`v1` wherever the catalog actually
publishes one — `local-storage-operator` genuinely version-pins (`stable-4.X`,
matching every other operator in this list). The other four
(`cluster-observability-operator`, `openshift-custom-metrics-autoscaler-operator`,
`kubernetes-nmstate-operator`, `cincinnati-operator`) only ever publish a single bare
channel (`stable` or, for `cincinnati-operator`, `v1`) — confirmed against each
package's public catalog listing/Red Hat docs 2026-12-15, not a shortcut taken here.
`cluster-observability-operator`'s `stable` pin specifically is unverified against the
live mirrored catalog — it ships channels more frequently than the others, so confirm
with `oc get packagemanifest cluster-observability-operator -o
jsonpath='{.status.channels[*].name}'` once a cluster exists.

### Mirroring an operator this repo doesn't already know about

`oc_mirror_operator_packages_extra` (`defaults/main.yaml`, default `[]`) is appended
to the end of the built-in list above — set it in `staging/inventory/inventory.yaml`'s
`vars:` block (not here) to mirror an operator this repo has no built-in entry for
(e.g. a customer-specific operator, or Red Hat AI/OCP AI add-ons). Same shape as every
entry above: a bare string for the catalog default, or a `{name, channel, catalog?}`
dict to pin one explicitly — same "must pin an explicit channel" rule applies. Entries
here fall into whichever batch they land in positionally (see "Batched mirroring"
below) — not isolated into their own batch — but the **full**, unbatched
`imageset-config.yaml` that actually ships to the bastion always includes every extra
entry regardless of batching, so this has no effect on what ultimately gets mirrored.
See `docs/cluster-upgrades.md` "Adding a new operator" for the full install/upgrade
procedure and how to avoid IDMS/ITMS conflicts with any operator mirrored outside this
pipeline entirely.

A package entry may also carry a `channels` list to mirror several channels (the
head of each) — used for `quay-operator` via `operator_catalog.quay.upgrade_path`,
since Quay can only be upgraded one minor channel at a time. `channel` stays the final
target (and the catalog `defaultChannel`).

### Updating a mirrored operator's channel

A pinned channel in `operator_catalog` is read by two different tools at two
different times — oc-mirror, on staging, potentially hours/days before install; the
matching `roles/ocp/configure_*` role's `Subscription` template, on the
bastion/cluster, at install time — but both now read the **same**
`operator_catalog.<key>.channel` value from `staging/inventory/inventory.yaml`, so a
bump only needs one edit. (This used to be a two-file edit, and a real mismatch did
happen live: `loki_channel`'s `stable-6.6` pin was correct when first set, then
silently dropped from the catalog by a later mirror run, failing `oc-mirror` outright
with the real cause buried in its own per-component logs rather than surfaced
clearly — see `tasks/main.yaml`'s "Fail if the oc-mirror run itself failed" for the
error-message improvement that followed.)

When a channel needs to change (OCP upgrade, or just re-verifying periodically —
catalogs can drop older channels even without an `openshift_version` bump):

1. Re-run `oc-mirror list operators --v1 --catalog <index>[:vX.Y] --package <name>`
   against the catalog/version actually in use to confirm the real current channel —
   don't assume a channel that worked last time still exists.
2. Update the matching entry in `operator_catalog` (`staging/inventory/inventory.yaml`).
3. Re-run `stage_mirror_content` (`--tags` isn't scoped finely enough to just the
   mirror step the way `bastion_prereqs` is for RPMs — a channel change needs the
   full "mirror to disk" re-run) before the next install/upgrade.

`quay-operator` was found missing from `oc_mirror_operator_packages` entirely while
documenting the old two-file-edit pattern (its `Subscription` is templated by
`configure_onprem_quay`, but nothing had ever mirrored it) — fixed by adding a
`quay` entry to `operator_catalog`. Worth treating this as a prompt to spot check:
any `roles/ocp/configure_*` role that creates a `Subscription`/`CatalogSource` needs
a corresponding `operator_catalog` entry; there's no automated check tying the two
together.

Before any of that, hardens sshd's `ClientAliveInterval`/`ClientAliveCountMax` on this
host (paired with `ServerAliveInterval`/`ControlPersist` in `playbooks/ansible.cfg`) —
the "mirror to disk" run can go quiet for long stretches with no stdout while pulling
large blobs, and at sshd defaults that idle period can get the SSH connection dropped
by something in between (NAT/firewall state timeout), failing the task with "Shared
connection to X closed" even though the host itself is healthy.

Writes `pull_secret` (`group_vars/all.yaml`) to `~/.docker/config.json` on this host
so `oc-mirror` can authenticate to `registry.redhat.io`/`quay.io` — this relies on
`pull_secret` being the standard pull secret downloaded from
console.redhat.com/openshift/install/pull-secret, which already bundles auths for
those registries alongside the cluster-facing ones. If you're using a pull secret
that's missing those entries, merge them in before running this role.

## Bastion RPMs — now `sync_bastion_rpms`

Mirroring the bastion's own OS-level RPM dependencies (`bastion_packages`/
`bastion_required_repos`, pinned in `staging/inventory/inventory.yaml`,
`reposync`/`resolve` via `bastion_rpm_sync_method`) used to be a tagged
(`bastion_prereqs`) block directly in this role's `tasks/main.yaml`. Split
out into its own `sync_bastion_rpms` role on 2026-11-17, at customer request: a full
`reposync` can run 8+ hours on its own, and the customer wanted to run/re-run it
independently of this role's separate, also-hours-long oc-mirror "mirror to disk"
step via a standalone playbook (`staging/playbooks/sync-bastion-rpms.yaml`), without
one blocking the other.

This role still imports `sync_bastion_rpms` (tagged `bastion_prereqs`, same tag as
before) so a combined `stage-and-package.yaml` run still produces both the content
mirror and the RPM sync in one pass — `--tags bastion_prereqs` on that playbook still
targets just the RPM-sync tasks, the same as when they lived here directly. See
`sync_bastion_rpms`'s own README for the `reposync`/`resolve` methods and
`bastion_rpm_sync_method`, and `package_bastion_rpms_bundle`'s README for why the RPM
output now ships to the bastion as its own tar.gz rather than inside
`package_bastion_bundle`'s main bundle.

## `oc_mirror_retry_times`/`oc_mirror_retry_delay`/`oc_mirror_image_timeout`

Customer-added, confirmed live as a fix for a separate failure mode: `oc-mirror`
failing outright with transient, multiple "manifest unknown"-style pull errors
mid-mirror — ordinary registry flakiness, not the multi-catalog commit-race defect
documented above. `oc-mirror --v2` exposes native retry/timeout flags for exactly
this: `--retry-times` (default `5`) and `--retry-delay` (default `30s`) retry a
failed image pull instead of failing the whole run immediately; `--image-timeout`
(default `30m`) caps how long `oc-mirror` waits on a single stuck pull before giving
up on it. Applied to **both** oc-mirror invocations in `tasks/main.yaml` (the primary
mirror-to-disk run and the self-heal retry below), since either can hit the same
transient pull issue. Unlike the multi-catalog defect, this isn't something the
scan/retry mechanism detects or recovers from on its own — these flags let `oc-mirror`
itself ride out a transient failure instead of needing a human to notice and re-run
the whole role.

## Batched mirroring

Confirmed live: mirroring a large batch of operators in one `oc-mirror` invocation
needs disk headroom proportional to the *whole batch's* combined working set all at
once, while the same operators mirrored a few at a time each stay well within the
same disk limit — the total bytes mirrored over time end up similar either way, but
one combined run's **peak** usage scales with how many operators are requested in
that single pass. This isn't an `oc-mirror` defect, just how a single-pass
"mirror everything requested" tool scales with request size.

`oc_mirror_operator_batch_size` (default `5`) splits `oc_mirror_operator_packages`
into fixed-size groups and runs a separate `oc-mirror` invocation per group
(`tasks/_mirror_operator_batch.yml`, looped from `tasks/main.yaml`'s "Mirror each
operator batch to disk"), so any one invocation's peak footprint stays bounded
regardless of how many operators are configured overall. Every pass shares one cache and one
archive directory, but **the archive is not additive on its own**: each `oc-mirror`
run deletes the `mirror_*.tar` files already in the destination and writes only what
its history (`archive/working-dir/.history`) hasn't archived yet (confirmed with
oc-mirror 4.22 — a rerun with everything already archived produced a 0-blob tar).
After each pass this role therefore moves the finished tar to
`oc_mirror_archive_parts_dir` as the next `mirror_NNNNNN.tar`, and moves all of them
back once the last pass is done. The bastion's disk-to-mirror step extracts every
`mirror_*.tar` in order (tested with two separately produced tars). Only
the first batch pulls the platform release channel (`imageset-config.yaml.j2`'s
`_imageset_include_platform`) — that's one-time content, not per-batch.
`oc_mirror_additional_images` get their own final pass, after the operator batches, so
a large image list doesn't add to the first batch's footprint and a failure there
doesn't redo the operator work. The exception is a single operator batch (all
packages fit in `oc_mirror_operator_batch_size`, or `oc_mirror_operator_packages` is
empty). Then the additional images go into that same pass, so the run produces one
archive tar, labelled `operator batch 1 + additional images (pass 1/1)`. In that case
a change to the additional-image list re-runs the whole pass on resume, operators
included. Batches are per operator **package**: a single large
operator (e.g. `rhods-operator`, ~148 images / ~390 GB) is never split.

The archive-gap scan/self-heal retry and the cache handoff (below) still run once,
after all batches complete, against the fully-populated cache — unchanged from
before batching existed. Error-checking (`mirroring_errors_*.txt`) happens per batch
instead, inside `_mirror_operator_batch.yml`, so an early batch's failure can't be
masked by a later batch succeeding and overwriting the same registered variables.

Batching bounds one invocation's working set, not the total: the cache and the
finished archives accumulate in the same workspace, so the end-of-run footprint is
roughly twice the mirrored content. See "Disk sizing" below.

Lower `oc_mirror_operator_batch_size` further if disk is still tight even at the
default; raise it to reduce the number of separate `oc-mirror` invocations once disk
headroom isn't a concern (fewer, larger invocations trade disk headroom for a
simpler/faster run — there's no "unbatched" option, minimum is 1).

## Reducing what gets mirrored

`oc_mirror_blocked_images` is a list of regexes rendered into the ImageSetConfiguration's
`blockedImages`. A match anywhere in the image reference is skipped, **including an
operator's relatedImages** — the only way to leave out images the bundle lists for
components you don't enable. Tested with oc-mirror 4.22.17 on a small operator
(`--dry-run`: 5 images, 3 with two regexes blocked); regex support needs 4.20+.
`oc_mirror_additional_images_exclude_regex` does the same for `additionalImages`.
Every run logs `Additional images: N listed, M excluded by <regex>, K to mirror`,
followed by the excluded images. The run fails before mirroring in two cases:
- **The regex matches an empty string.** A leading, trailing or doubled `|`, as in
  `cuda|rocm|`, or something like `.*`, matches every image. A customer run lost all
  its additional images to a trailing `|` (2026-12-18).
- **The regex excludes every listed image.** To mirror none on purpose, set
  `oc_mirror_additional_images: []` instead.

Block only what the enabled components can't pull: anything still referenced by an
enabled component fails with `ImagePullBackOff`. Check the effect before a long run —
`oc-mirror --v2 --dry-run` writes the image list to `working-dir/dry-run/mapping.txt`.
See `docs/openshift-ai-test-runbook.md` for an OpenShift AI example.

## Incremental bundles

oc-mirror archives only content its history (`archive/working-dir/.history`) hasn't
recorded, so after the first bundle each bundle carries only what's new. The bastion
keeps earlier bundles' content in its registry and in `deploy_mirror_registry`'s
persistent cache, so that's enough — **as long as every bundle is transferred and
applied, in order**.

After packaging, `record_bundled_history.yml` copies the history as of that bundle to
`oc_mirror_bundled_history_file`. The next run treats those blobs as already on the
bastion: the archive-gap scan doesn't flag repos whose missing blobs an earlier bundle
carried, and the cache handoff (rebuilt from scratch each run) skips them. Before this,
every refresh flagged all previously mirrored repos and re-shipped their blobs in the
handoff. A run that was never packaged doesn't count — its content is carried again.
Verified with oc-mirror 4.22.17 on two small images (scan and handoff, plus an
incremental disk-to-mirror against a persistent bastion cache).

If a bundle was lost, or the bastion's registry/cache was rebuilt, set
`oc_mirror_force_restart: true` once: it discards the history and the record, so the
next bundle carries everything.

Each run writes `archive/bundle-info.json` (`incremental`, `earlier_bundle_blobs`,
`created`), which travels in the bundle. The bastion uses it to catch the two ways
the chain breaks:
- `deploy_mirror_registry` refuses an incremental bundle if its cache has no record
  of an earlier push (`<oc_mirror_cache_dir>/.pushed-bundles`, written after every
  successful push).
- `unpack_bastion_bundle` refuses to replace a bundle that was never pushed.

Both failures tell you to re-bundle with `oc_mirror_force_restart: true`. See those
roles' READMEs.

`oc_mirror_staging_cache_dir` was called `oc_mirror_cache_dir` until 2026-12-17. It
was renamed because the bastion uses `oc_mirror_cache_dir` for its own persistent
cache, and `package_bastion_bundle` ships every inventory var to the bastion. Setting
the old name in the inventory to move the staging cache also moved the bastion's
cache, so the bastion lost track of earlier bundles' content. The role now prints a
warning if `oc_mirror_cache_dir` is set on staging. Rename it in the inventory, unless
you really mean the bastion's cache.

## Clearing the cache

`oc_mirror_cleanup_cache_after_bundle: true` (default `false`) deletes the cache and
the cache handoff at the end of `stage-and-package.yaml`, after checking that the
bundle and its `.sha256` exist. Nothing downstream needs them: the bundle holds its own
copy, and the bastion uses its own cache. The history is kept, so the next bundle is
still incremental, but its first run re-downloads all content (several hours for a
large set such as `rhods-operator`). The archive tars under `archive/` are also in the
bundle and can be deleted by hand once the transfer is confirmed — that frees about as
much again without a cold start.

## Reading the run log

Each run prints its state so reruns are easy to follow:

- `FRESH run` or `RESUMING an interrupted run`, and whether the bundle is incremental.
- `RESUMED: skipping <pass>` for passes an earlier run finished; `COMPLETED <pass>`
  with the saved tar name and size for each pass that ran; `FAILED <pass>` with
  oc-mirror's console errors when a pass wrote no archive.
- `COMPLETED all mirror passes`, then the archive-gap scan and cache handoff results
  (repos checked, gaps, blobs linked/skipped).
- `COMPLETED stage_mirror_content`, then `COMPLETED bundle record` after packaging and
  `COMPLETED cache cleanup` when enabled.

## Resuming a run

Each finished pass is recorded in `archive-parts/.completed-passes`, keyed by a checksum
of the pass's rendered ImageSetConfiguration. If a run fails, rerunning skips the
recorded passes, keeps their saved tars and carries on; a pass whose config changed
runs again. The record (and the earlier-bundle baseline taken at the start of the run) is cleared
when the run completes, so the next run starts over
(incrementally, via oc-mirror's history). Rerunning a pass that has no record — for
example batch 1 after deleting `archive-parts` — is safe but writes an extra small tar,
because oc-mirror archives only what its history hasn't recorded (e.g. 42 GB, then
3.1 GB). Set `oc_mirror_force_restart: true` to discard the saved passes,
`archive/working-dir/.history` and the bundled-history record, so everything is
archived again from the cache.

## A pass that writes no archive fails the run

If oc-mirror can't resolve the configuration — typically a package or channel a batch
pins that the catalog doesn't have — it stops after collecting the catalogs, prints the
error only to its console (not to `working-dir/logs/oc-mirror-*.log`), exits nonzero
(4 in testing) and writes no tar. Such a log ends with `mirror time` and `Goodbye` and
no `Results` or `Preparing the tarball` lines. Every successful run writes a tar, even
when nothing is new, so a pass without one now fails with oc-mirror's console errors in
the message and isn't recorded as completed; fix the cause and rerun to resume.
Earlier, it was logged as a warning and the run carried on without that batch.

## `cluster-resources` is empty after mirror-to-disk

Expected: oc-mirror creates the IDMS/ITMS/CatalogSource manifests in
`working-dir/cluster-resources/` during disk-to-mirror, which runs on the bastion
(`deploy_mirror_registry`) with the full, unbatched config — one set covering every
operator, whatever the batching.

## Recovering an archive that was replaced by a rerun

Symptom: `mirror_000001.tar` is far smaller than the cache (e.g. 57 GB against a
392 GB cache) after a run that took the opt-in self-heal retry, or after earlier
versions of this role ran several passes. The cache is intact; only the archive is
short. To rebuild it, move the short tar away, delete
`<oc_mirror_workspace>/archive/working-dir/.history`, and run the role again: with a
warm cache and no history, oc-mirror archives everything again (verified on a small
image set; expect cache + full archive on disk, e.g. ~800 GB for `rhods-operator`).

## Disk sizing

`oc-mirror` needs the blob cache **and** the tar archives on disk at once, so plan for
about twice the content size (measured: `rhods-operator` alone ~392 GB cache + ~392 GB
archive; with 48 RHOAI additional images ~662 GB cache). `package_bastion_bundle` then
builds the final bundle tar from hardlinked content, which needs roughly another copy
of the archive. `bastion_bundle_remove_archive_tars: true` (the default) moves the tars
into the bundle instead, so that copy isn't kept. See that role's README, "Reducing peak
disk use".

| Variable | Default | Purpose |
|---|---|---|
| `staging_root_dir` | `/opt/staging` | Move the whole workspace to a larger volume |
| `oc_mirror_staging_cache_dir` | `<workspace>/cache` | Put the cache on a separate volume from the archive, so each needs only its own share |
| `oc_mirror_min_free_gb` | `0` | Total free GiB the run needs; checked once, before the first pass that runs (0 = only log free space). Later passes just log free space, since it shrinks as passes finish |
| `oc_mirror_additional_images_exclude_regex` | `""` | Skip additional images matching the regex, e.g. `cuda\|rocm` when there are no GPUs |

Every pass logs free space on both volumes, so a shortfall shows up before a
multi-hour pass rather than at tar creation.

**Don't clear the cache between passes.** The archive-gap scan and the cache handoff
read the whole cache after the last pass, and oc-mirror re-downloads anything already
mirrored if the cache is gone (tested). See "Clearing the cache" for clearing it after
the bundle is packaged.

## `oc_mirror_job_timeout`: a hard kill ceiling, shared by every batch and the self-heal retry

`oc_mirror_job_timeout` (default `28800`, 8h — raised from `14400`/4h) isn't just a
polling budget: it's the `async:` value Ansible enforces as a hard kill timeout on the
background job itself, for **every** per-batch "Mirror ... to disk" invocation above
and the "Re-run oc-mirror once in place to self-heal archive gaps" task below — each
gets its own independent ceiling of this same value. Confirmed live (before batched
mirroring existed, when this was a single invocation covering every operator at
once): a real customer run needed to double the previous 4h default to run reliably,
almost certainly because the self-heal retry was firing on (effectively) every run
(see "Known oc-mirror --v2 defect" above). Raising this doesn't make the retry fire
less often — it only gives each invocation enough headroom not to be killed mid-run;
see "Why the self-heal retry isn't actually automation-specific" below for why the
retry itself can't be tuned away by this var.

## Progress reporting

The `oc-mirror` invocation runs `async: {{ oc_mirror_job_timeout }}, poll: 0` instead
of blocking synchronously, and `tasks/_poll_oc_mirror_progress.yml` prints a `debug`
message with bytes written to the local archive so far every `oc_mirror_poll_interval`
seconds, until `async_status` reports the job finished — same general pattern as
`package_bastion_bundle/unpack_bastion_bundle`/`package_staging_bundle/unpack_staging_backup_bundle`'s
progress polling, except there's no known total size to mirror against up front here,
so this reports progress-so-far rather than a percentage. Unlike v1 (which wrote a
single `.oc-mirror.log` this task used to grep for a blob count), v2 logs
per-component under `archive/working-dir/logs/` with filenames not yet verified
against a real run — reporting on destination-directory size instead avoids depending
on that layout.

`tasks/main.yaml`'s "Poll and report oc-mirror progress" task loops
`_poll_oc_mirror_progress.yml` a fixed number of times (`oc_mirror_job_timeout /
oc_mirror_poll_interval`, so always in lockstep with the async ceiling), rather than
that file recursively `include_tasks`-ing itself — it used to, and a real multi-hour
run at the original 15-second interval hit Ansible's "maximum recursion depth
exceeded" (confirmed live: each recursive `include_tasks` call adds its own stack
frame, and a 4-hour job at 15s/poll is roughly 960 levels deep). Looping the
`include_tasks` call from the top keeps stack depth constant no matter how many times
it fires, so `oc_mirror_poll_interval` is now free to be tuned for responsiveness
without reintroducing that failure mode. `_poll_oc_mirror_progress.yml` isn't meant to
run standalone; it depends on `_stage_mirror_job` set in `tasks/main.yaml`.
