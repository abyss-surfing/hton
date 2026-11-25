# Cloudflare Tunnel for HTON VLESS/WSS

This opt-in route runs an additional Xray origin and a named Cloudflare Tunnel
connector on the HTON host. The origin listens on `127.0.0.1:18080` inside the
containers' shared network namespace. Docker publishes no ports for this route.
TLS terminates at Cloudflare. Existing HTON listeners are managed separately.

Create a remotely managed tunnel in Cloudflare and add a public application
route for the dedicated test hostname, for example `edge.example.com`. Set the
service URL to `http://127.0.0.1:18080` and allow WebSockets. The published DNS
record targets the tunnel. Keep the origin address out of public A and AAAA
records if the VPS itself must remain private. Put any public direct fallback
on a separate VPS.

From the installed HTON root, create `.secrets/cloudflare-wss/` with mode
0700. Add these owner-only (0600) files:

- `hostname` contains the public test hostname.
- `image` contains the official `cloudflare/cloudflared@sha256:…` image
  reference pinned to a selected release supporting `--token-file` (2025.4.0
  or later).
- `token` contains the connector token from the named tunnel. Keep it on the
  target or in the private HTON secrets repository.

Run as the directory owner with Docker Compose and Docker access:

```sh
python3 lib/minimum/cloudflare_wss.py prepare
python3 lib/minimum/cloudflare_wss.py up
python3 lib/minimum/cloudflare_wss.py status
```

`prepare` creates the stable UUID and WebSocket path, renders the private
configuration and writes `profile.uri`. `up` validates the Xray configuration
before starting the services. `status` reports container status. Confirm tunnel
health in Cloudflare and import the URI into D6ton. For Discovery, bind the
private profile's `test.server_id` to the Taenarum inventory entry and set
`test.protocols.vless-wss` to the URI. Run both `--iface=direct` and
`--iface=wsl`. Confirm the public hostname carries VPN traffic and that an
external client cannot reach the WSS origin port on either VPS address family.

`python3 lib/minimum/cloudflare_wss.py down` stops this route and preserves its
credentials for later use. Remove the published application route in Cloudflare
if retiring the hostname.
