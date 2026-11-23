# sync_bastion_rpms

## tl;dr

Mirrors the bastion's OS-level RPM dependencies on staging, since the bastion has no
internet route of its own.

### To use this correctly:

- `bastion_rpm_sync_method`/`bastion_packages`/`bastion_required_repos` are pinned
  once in `staging/inventory/inventory.yaml` (single source, shared with
  `configure_bastion_services` — no more keeping two copies in sync by hand).
- Set `debug_vars: true` (inventory.yaml) to print the RPM sync vars in effect
  (`bastion_rpm_sync_method`, `mirror_installers_dir`,
  `bastion_rpm_resolve_installroot`, `bastion_required_repos`) before syncing.
- Don't add `mirror_installers_dir`/`bastion_rpm_resolve_installroot` overrides to
  the shared `inventory.yaml` expecting them to reach the bastion — they're blocked
  from propagating (see `package_bastion_bundle`'s README).

## Full Details:

Mirrors the bastion's own OS-level RPM dependencies (`dnsmasq`, `httpd`, `tmux`,
`bind-utils`, `nmstate` by default) on the internet-connected staging host, for
offline install on the bastion — which has no internet route to reach RHUI/dnf repos
at all.

Split out of `stage_mirror_content` on 2026-11-17 at customer request: a full
`reposync` of `bastion_required_repos` can run 8+ hours on its own, and the customer
wanted to run/re-run that independently of the separate, also-hours-long oc-mirror
"mirror to disk" step, without one blocking the other.

## Two ways to run this

- **Standalone**: `staging/playbooks/sync-bastion-rpms.yaml` — just this role, plus
  `package_bastion_rpms_bundle` to produce the separate tar.gz. Use this to
  refresh/retry the RPM sync on its own schedule, independent of `stage-and-package.yaml`.
- **As part of the combined flow**: `stage_mirror_content` still imports this role
  (tagged `bastion_prereqs`), so a normal `stage-and-package.yaml` run produces both
  the content mirror and the RPM sync in one pass, same as before the split.
  `--tags bastion_prereqs` on that playbook still targets just this role's tasks, the
  same as it did when they lived directly in `stage_mirror_content`.

## `bastion_rpm_sync_method`: `reposync` (default) vs `resolve`

- **`reposync`** (default, deliberate customer choice, not the smallest possible
  transfer): mirrors `bastion_required_repos` **wholesale** — every RPM in each
  listed repo, not just `bastion_packages`' own dependency closure. `--download-metadata`
  carries over each repo's own published `repodata/` directly (no `createrepo_c` step
  needed); `--delete` prunes RPMs dropped from the upstream repo on a re-run so this
  doesn't grow unbounded. One subdirectory per repoid lands under
  `mirror_installers_dir/bastion-rpms/`.
- **`resolve`** (opt-in): the original, narrower `dnf download --resolve` approach.
  In its original form this was confirmed unreliable **twice** against two unrelated
  package families (`git-core`, then the full `apr-util`/`libapr-1`/`libaprutil-1`
  chain `httpd-core` needs): plain `dnf download --resolve` resolves dependencies
  against the rpmdb of whatever root it runs against — this staging host's own real
  root, by default — so a dependency already satisfied here (even transitively, even
  by something unrelated already installed) is silently dropped from the download
  set. The bastion starts with none of staging's pre-existing packages, so a closure
  that "resolved cleanly" here can still fail a depsolve there (confirmed live: the
  second failure surfaced as `configure_bastion_services`' `dnf install` on the
  bastion failing outright with `nothing provides apr-util-1(dbm)...` /
  `libapr-1.so.0()...` / `libaprutil-1.so.0()...`).

  **Fixed** by resolving against a brand-new, empty installroot
  (`bastion_rpm_resolve_installroot`, wiped and reinitialized with `rpm --initdb` on
  every run) instead of staging's real root — a standard dnf technique for exactly
  this class of problem. With no packages "already installed" in that root, nothing
  is ever treated as pre-satisfied, so the downloaded closure is complete regardless
  of what staging itself happens to have installed — the same correctness guarantee
  `reposync` gets structurally, without `reposync`'s full-repo transfer size.
  **Unverified against a live run yet** — if a depsolve gap is ever confirmed again
  after this fix, suspect the `--installroot`/`--releasever`/`--setopt=reposdir`
  flags in `tasks/main.yaml` first, not the `--resolve` approach itself.

  Downloads into a single flat directory and needs `createrepo_c` (installed from
  `bastion_required_repos` itself) to turn it into a real repo afterward.

**`bastion_rpm_sync_method`/`bastion_packages`/`bastion_required_repos` are single-sourced
in `staging/inventory/inventory.yaml`** — this role and `configure_bastion_services`
both consume the same values, so the two copies can no longer drift out of sync with
each other.

`bastion_required_repos` must already be attached to *this* staging host's
subscription (just not necessarily enabled by default) — passed as `--enablerepo` on
the `reposync`/`download` command itself rather than toggled host-wide via
`subscription-manager`, so this role doesn't leave staging's own repo configuration
changed as a side effect. Keep this list, and the RHEL major version staging/the
bastion are actually provisioned from, in sync with the real subscriptions attached
to both hosts.

**`bastion_rpm_reposync_max_parallel_downloads`** (default `10`) sets `reposync`'s
`--setopt=max_parallel_downloads`. dnf's own default (3, even with multiple
`--repoid`s passed) leaves most of a typical staging host's bandwidth idle during the
full BaseOS+AppStream mirror — confirmed live: a real run projected 10+ hours at the
dnf default given the tens-of-GB transfer size (AppStream's many module streams in
particular). This only changes download concurrency, not what gets mirrored; tune it
down if staging's own network or disk I/O turns out to be the actual bottleneck
instead of request concurrency.

## SELinux and `bastion_rpm_resolve_installroot`

If this path sits on a custom mountpoint (e.g. a secondary data volume) with no
`file_contexts` pattern of its own, SELinux labels everything under it
`unlabeled_t`/`mnt_t` by default — too restrictive for `rpm --initdb`/`--installroot`
under Enforcing mode (confirmed against a customer environment: `mnt_t` alone, via a
manual `semanage fcontext -a -t mnt_t`, did not resolve it). This role sets an
SELinux fcontext **equivalence to `/`** on `bastion_rpm_resolve_installroot` instead
— the same technique `mock`'s own policy uses for build roots — so its contents get
labeled as if they really lived at that absolute path, regardless of which volume
it's actually mounted on. Skipped (not failed) if `semanage` isn't installed.

`restorecon` only relabels paths that already exist on disk — it can't label
something that hasn't been created yet. Since the installroot is wiped and recreated
empty before this runs, `restorecon -R` on its own has nothing under the top-level
directory to apply the equivalence to, leaving it at the equivalence-derived `root_t`
context (the same type the real `/` has) — and `rpmdb_t` (the domain `rpm`/`rpmdb`
run under) has no generic write/create access there, same as on a real system. That
caused a confirmed-live failure: `rpm --initdb` denied with an AVC `write` denial on
the installroot's own top directory when it tried to create `usr/lib/sysimage/rpm/`
from scratch. Fixed by pre-creating the FHS skeleton (`usr/lib/sysimage/rpm`,
`var/lib/rpm`, `var/cache/dnf`, `var/lib/dnf`, `var/log`, `etc`) before `restorecon`
runs, so it has real directories to relabel to their real-path equivalents (e.g.
`usr/lib/sysimage/rpm` → `rpm_var_lib_t`) ahead of `rpm --initdb`/`dnf --installroot`
needing to write there.

## Where the output goes

RPMs land under `{{ mirror_installers_dir }}/bastion-rpms` — the same directory tree
`stage_mirror_content` downloads the `oc-mirror`/`mirror-registry`/`openshift-install`/`oc`
tool tarballs into, but packaged to the bastion separately: see
`package_bastion_rpms_bundle`'s README for why this ships as its own tar.gz rather
than inside `package_bastion_bundle`'s main bundle.
