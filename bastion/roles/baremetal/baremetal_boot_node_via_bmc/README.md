# baremetal_boot_node_via_bmc

## tl;dr

Mounts the agent ISO via BMC virtual media (Redfish) and power-cycles the node.

### To use this correctly:

- Set `bmc_address`/`bmc_username`/`bmc_password`/`iso_http_url` in inventory —
  this role fails fast if any are missing.
- If `VirtualMediaInsert` fails with `"VirtualMedia resource not found"`, set
  `bmc_virtual_media_category: Systems` (default `Manager`) — a known firmware
  variance across iDRAC9/10 versions.
- Set `debug_vars: true` (inventory.yaml) to print the BMC vars in effect
  (excluding credentials) before the Redfish calls run.

## Full Details:

Mounts the agent ISO via BMC virtual media and power-cycles the node to boot it —
confirmed against Dell iDRAC9/10 (the target hardware, PowerEdge R7725), which
implements standard Redfish with no vendor-specific payload beyond naming the
Manager/System resource IDs (`bmc_manager_resource_id`/`bmc_system_resource_id`,
defaulted to iDRAC's fixed names).

Fails fast if `bmc_address`/`bmc_username`/`bmc_password`/`iso_http_url` aren't set
(staging/inventory/inventory.yaml's vars block), so it can't silently no-op in a
full-setup run.

## Flow

1. `VirtualMediaInsert` (category `bmc_virtual_media_category`, default `Manager`)
   mounts `iso_http_url` — point this at the ISO as served by
   `configure_bastion_services` (`http://<bastion>/sno-iso/agent.x86_64.iso`). If this
   fails with `"VirtualMedia resource not found"`, that firmware doesn't expose
   `VirtualMedia` under the Manager resource — set `bmc_virtual_media_category:
   Systems` instead (confirmed live as a real firmware variance across iDRAC9/10
   versions).
2. `SetOneTimeBoot` (category `Systems`) to `Cd`, with `boot_override_mode` matching
   `bmc_boot_mode` (`Uefi` by default — set `Legacy` if the server's configured boot
   mode doesn't match).
3. `PowerForceRestart`, then poll `GetSystemInventory` until `PowerState == 'On'`
   (20 retries × 15s) before handing off. The `until` condition checks
   `redfish_facts.system.entries`' length through `default([])` before indexing —
   without it, a poll where that path isn't populated yet (e.g. a transient BMC
   response right after the power command) makes the condition template itself
   raise (`'dict object' has no attribute 'redfish_facts'`), which aborts the task
   immediately instead of retrying. Confirmed live against real iDRAC hardware —
   same failure mode as `wait_for_sno_install`'s `ClusterVersion` wait.
   **`GetSystemInventory`, not `GetSystemInfo`**: confirmed live as a second firmware
   variance on this hardware — `GetSystemInfo`'s `entries` come back as a plain list
   of dicts (hence the original `selectattr('PowerState', ...)` filter), but this
   firmware's `GetSystemInventory` response nests each entry as a `[name, dict]` pair
   instead, so the condition indexes `entries[0][1].PowerState` rather than
   filtering. Set `debug_vars: true` to also capture the raw Redfish response via the
   `Debug: capture/show BMC system info` tasks if a future firmware variance needs
   diagnosing the same way.

Agent-based install takes it from there (boots the ISO, applies
`agent-config.yaml`/`install-config.yaml`, starts the assisted-installer service) —
`roles/ocp/wait_for_sno_install` polls cluster-level install progress separately;
this role's job ends once the node is confirmed powered on with the ISO mounted.

## If a different BMC vendor is ever used

Everything here is standard Redfish (`community.general.redfish_command`/
`redfish_info`) except the two resource-ID defaults, which are iDRAC's fixed naming.
Override `bmc_manager_resource_id`/`bmc_system_resource_id` per vendor; the task
logic itself should need no changes for any Redfish-compliant BMC (iLO, generic
OpenBMC, etc.), though this hasn't been validated against anything but iDRAC9/10.
