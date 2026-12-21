# Use MACE from other devices

MACE listens only on loopback (`127.0.0.1`). To use it from another computer, a phone or a tablet, put a **private** HTTPS reverse proxy in front of it and tell MACE the proxy's exact address with `--public-origin`.

> [!WARNING]
> Never expose MACE on the public internet: no port forwarding, Tailscale Funnel or other public tunnel. MACE can't tell whether a proxy is private. Anyone who reaches the address sees the pairing page, and only the pairing code and agent credentials stand in their way.

## Set up a private proxy

Any reverse proxy that serves HTTPS on a private network works. This example uses [Tailscale Serve](https://tailscale.com/kb/1312/serve), which only devices in your tailnet can reach. On the computer that runs MACE:

```bash
tailscale serve --bg --https=443 http://127.0.0.1:7820
tailscale serve status        # shows the address, such as https://mace.example.ts.net
```

Then start MACE with that address:

```bash
mace serve --public-origin https://mace.example.ts.net
```

For the background service, pass the same option to the installer, which writes it into the service:

```bash
mace install-service --start --public-origin https://mace.example.ts.net
```

The value must be one exact `https://` DNS name, optionally with a port. MACE refuses `http://`, IP addresses, wildcards, paths, queries and credentials. MACE still binds only to loopback, accepts this one extra host, and doesn't read `X-Forwarded-*` headers.

## Pair a browser on another device

Open the public address on the other device. Get a pairing code by running `mace pair` on the computer that runs MACE; it works only there. The public address is a separate site from `http://127.0.0.1:7820`, so each is paired separately. Over HTTPS the session cookie is marked `Secure`.

## Connect agents

Use the public endpoint, such as `https://mace.example.ts.net/mcp`, in every client, including agents on the computer that runs MACE:

```bash
claude mcp add --transport http --scope user mace https://mace.example.ts.net/mcp
```

With `--public-origin`, the public endpoint is MACE's only OAuth resource. A client that still uses `http://127.0.0.1:7820/mcp` is sent to the public address to sign in, and may stop with an error such as "protected resource does not match". Switch it to the public endpoint, or give it a client token, which works on both addresses. OAuth connections approved for the loopback address must be approved again.

For Claude Desktop, use the public endpoint in the `mcp-remote` arguments and drop `--allow-http`. See [connect agents](connect-agents.md).

File uploads from agents (`create_upload`) use the address the agent connected on, so they work through the proxy too.

## What stays local

- `mace pair` works only on the computer that runs MACE.
- Vault approval pages open on that computer's own desktop, at the loopback address.
- Hosted connectors in claude.ai or ChatGPT run outside your private network and still can't reach MACE.
