# D-0019 Agents may start OpenTunnel tunnels

Status: decided by the founder, 2026-12-02. Replaces the "only the founder starts a tunnel" rule in D-0012; the rest of D-0012 stands.

## Decision

- Agents may start OpenTunnel tunnels (`opentunnel ...`) when the founder asks for one or a task contract calls for it.
- Agents remove every tunnel they start as soon as it is no longer needed, and report that they did.
- Tunnel URLs are still secrets: never committed or written into task records, logs or handoff notes (D-0016).
- Anything exposed through a tunnel must have its own authentication, unless it is a short one-off the founder asked for.
- Other tunnel tools (`cloudflared`, `ngrok`) stay denied.
