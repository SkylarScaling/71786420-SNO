# upgrade_operator_channels

Steps an existing OLM Subscription through a list of channels, one at a time, so an
upgrade never skips a minor OLM has no path over (a Subscription pointed straight at a
far channel just stays on the installed version, with no error).

## tl;dr

### To use this correctly:
- Feature roles call it before applying their own Subscription template, with
  `uoc_name`, `uoc_namespace`, `uoc_target_channel`, `uoc_upgrade_path`.
- Operators with a path today: Quay, ODF, LVMS (one minor per step) and Loki/Logging
  (up to N+2 per step, via `upgrade_logging_operators`).
- Set the intermediate channels in `operator_catalog.<key>.upgrade_path` in
  `staging/inventory/inventory.yaml`; `stage_mirror_content` mirrors each one.
- It does nothing on a fresh install.

## Full Details

- The installed minor is read from the Subscription's installed CSV (`...v<M>.<N>.x`) and
  compared with each channel's `-<M>.<N>` suffix. Only channels above the installed
  minor are applied; the target is always applied last.
- It fails **before changing anything** if a step exceeds `uoc_max_minor_step` (1, or 2
  for Logging/Loki), naming the missing intermediate channels.
- Each step patches the Subscription channel, then waits for the installed CSV to match
  the resolved CSV, to be that channel's minor, and to be `Succeeded`.
  `uoc_wait_all_csvs` also waits for every CSV in the namespace (used for ODF, whose
  sub-operators odf-operator subscribes itself); `uoc_post_hop_tasks` runs a caller's
  tasks after each step (Quay waits for its `QuayRegistry`).
- Channel names that don't end in `-<major>.<minor>` skip the minor checks.
- Unverified live: that each channel's head bundle is reachable from the previous one
  when only heads are mirrored, and the limits of N+2 for Logging/Loki (from Red Hat's
  docs, not tested here).
