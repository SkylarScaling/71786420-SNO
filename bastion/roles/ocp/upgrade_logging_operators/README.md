# upgrade_logging_operators

Moves the Loki Operator and the Cluster Logging operator through any upgrade channels
together. Red Hat requires both on the same channel, Loki updated first, and no jump
larger than N+2, so each channel is applied to Loki then Logging before the next one.

Both use `operator_catalog.logging.upgrade_path`; `operator_catalog.loki.channel` must
equal `operator_catalog.logging.channel` (the role fails otherwise). Runs first in
`configure-logging.yaml`; a no-op on a fresh install. Steps are done by
`upgrade_operator_channels`. Not automated: adding the v13 schema to an existing
LokiStack before moving to 6.x, which Red Hat's docs require.
