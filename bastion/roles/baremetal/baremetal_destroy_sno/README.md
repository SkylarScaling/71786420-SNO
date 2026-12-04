# baremetal_destroy_sno

## tl;dr

Powers off the SNO node, boots a customer-supplied rescue image via BMC virtual
media to wipe the install disk, then cleans up locally generated install artifacts
so the node can be reinstalled from scratch. Requires
`baremetal_destroy_sno_confirm: true` (`-e`), same pattern as `simulate_node_failure`.

### To use this correctly:

- **Requires a customer-prepared rescue/live ISO** staged on the bastion and served
  via `configure_bastion_services`' `iso_serve_dir`, pointed at by
  `baremetal_rescue_iso_http_url` — this repo doesn't build or mirror one (no
  internet route to fetch one even if it tried). See "Rescue image requirements"
  below for what it needs to boot into.
- Requires `sno_root_device` set (now mandatory for any bare-metal deployment, not
  optional — see `baremetal_generate_agent_iso`'s README) — this is the exact disk
  wiped.
- **Unverified against real hardware** — built per the design discussed with the
  customer (2026-12-04), not yet exercised against a live destroy run. See "Known
  gaps" below before relying on this for a real teardown.

## Full Details:

Unlike AWS, there's no API call that tears down a physical server — "destroy" here
means wiping the install disk and re-generating/re-mounting the install ISO so the
single node can be reinstalled from scratch.

## Flow

1. **Done, confirmed live**: Redfish `PowerForceOff` via the real BMC, using the same
   `bmc_address`/`bmc_system_resource_id` vars as `baremetal_boot_node_via_bmc`.
2. **Done, not yet verified live**: boot the rescue image via BMC virtual media, by
   reusing `baremetal_boot_node_via_bmc` itself (`include_role`, `iso_http_url`
   overridden to `baremetal_rescue_iso_http_url`) rather than duplicating its
   insert/one-time-boot/power-cycle tasks — the Redfish mechanics are identical
   regardless of which ISO is mounted.
3. **Done, not yet verified live**: wait for the rescue image to accept SSH
   connections at `rendezvous_ip` (`wait_for`, `baremetal_rescue_ssh_wait_timeout`
   default 600s), then run `baremetal_destroy_sno_wipe_command` over SSH as
   `baremetal_rescue_ssh_user` using `baremetal_rescue_ssh_private_key_path` — same
   `ssh ... -o StrictHostKeyChecking=accept-new` pattern
   `configure_scheduled_backup_export`'s CronJob uses to reach the bastion, just run
   directly here instead of from inside a Job.
4. **Done**: eject the rescue virtual media (`VirtualMediaEject`, requires the same
   `virtual_media.image_url` the Redfish module needed for the insert) and power the
   node back off, so it doesn't loop re-booting into the rescue image.
5. **Done**: removes the locally generated `install_dir` content so a re-run
   regenerates install-config/agent-config/ISO from current vars.

## Rescue image requirements

This repo has no mechanism to inject configuration into a rescue boot the way
`agent-config.yaml` configures the real install — the customer's rescue image has to
arrive already able to:

- **Get a reachable IP at `rendezvous_ip`** — either via DHCP on the same network the
  real install uses, or a static network config baked into the image. Not verified
  either way; confirm the chosen rescue image's own boot behavior before relying on
  this.
- **Accept SSH as `baremetal_rescue_ssh_user`** using the public half of
  `baremetal_rescue_ssh_private_key_path` pre-authorized — this repo can't inject an
  `authorized_keys` entry at boot time, unlike the real install's
  `agent-config.yaml`. Bake the key in when building/customizing the rescue image.
- **Have `wipefs`/`sgdisk` available** (or whatever `baremetal_destroy_sno_wipe_command`
  is overridden to) — most general-purpose rescue/live Linux images ship both; a
  minimal custom-built image may not.

A small custom-built live image (e.g. a minimal Fedora/RHEL-based ISO with a
baked-in SSH key and `wipefs`/`sgdisk`) is likely the most reliable option, over a
stock distro live ISO that may not have predictable network/SSH behavior out of the
box — not yet decided/built for this customer's environment.

## Known gaps

- **The wipe command itself is a generic guess**, not validated against the target
  R7725 hardware's actual disk/controller presentation. `wipefs --all --force
  {{ sno_root_device }} && sgdisk --zap-all {{ sno_root_device }}` only clears
  partition-table metadata on a directly-addressable block device — if the hardware
  RAID controller needs its own reset (e.g. `perccli`/`megacli` to clear a virtual
  disk, not just wipe what the OS sees as a plain block device), this won't actually
  reset it at the controller level. Override `baremetal_destroy_sno_wipe_command`
  per-environment if the real hardware needs something different, and verify the
  reinstall actually succeeds cleanly after a real wipe before trusting the default.
- **`ForceRestart` powering the node on from `Off`** is assumed, not confirmed, for
  this specific flow — confirmed live for the agent-ISO boot path (which also starts
  from `Off` on a fresh install), so likely fine, but not independently verified here.
- **No independent confirmation the wipe actually ran** — the SSH command's exit
  status is checked (a non-zero exit fails the task), but there's no post-wipe
  read-back (e.g. re-reading the partition table) confirming the disk is actually
  clear before this role proceeds to eject media and power off.
- **No rescue image has been built or validated yet** — see "Rescue image
  requirements" above. `baremetal_rescue_iso_http_url` has no example/reference image
  staged anywhere in this repo or its docs.

Revisit all of the above against a real destroy run once hardware access allows it —
per the project's own "Known stubs" policy, don't treat gaps here as bugs until a
live run surfaces real behavior to correct against.
