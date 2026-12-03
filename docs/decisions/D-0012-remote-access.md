# D-0012 OpenTunnel started by the founder, app password, read-only plus HALT

Status: decided by the founder, 2026-12-02; merge clause superseded by D-0024

## Decision

- Remote access uses OpenTunnel (https://opentunnel.xyz, source `anomalyco/opentunnel`): `opentunnel route add PORT` gives a random public `*.opentunnel.xyz` URL. TLS ends on the founder's Mac, so the relay cannot read traffic.
- ~~Only the founder starts a tunnel. Agents never start public tunnels.~~ Superseded by D-0019: agents may start OpenTunnel tunnels.
- The URL is public, so the dashboard requires its own password. The password lives in the founder's local environment, never in the repo. Logins are rate-limited.
- The dashboard is read-only, plus one action: **HALT** (cancel all orders, close all positions, halt). HALT can only reduce risk. Resuming trading, and every other control, is only in the local CLI.
- Tunnel URLs are treated as secrets: never committed or written into task records.
- PRs that touch the tunnel, the dashboard login or HALT are merged by the founder (D-0015).
