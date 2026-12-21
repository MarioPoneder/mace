# Troubleshooting

## Find the logs

MACE writes errors, including why a job failed, to standard error.

| How MACE runs | Logs |
| --- | --- |
| `mace serve` in a terminal | That terminal |
| macOS service | `service.stderr.log` and `service.stdout.log` in the data directory |
| Linux service | `journalctl --user -u mace` |

For example, on macOS with the default data directory:

```bash
tail -n 50 "$HOME/Library/Application Support/MACE/service.stderr.log"
```

An `INTERNAL_ERROR` that an agent sees never carries details; the log has them.

## MACE doesn't start or the page is blank

- **Port or data directory in use:** another MACE is running. Stop it, or unload the service, before starting another. One data directory serves one process.
- **"Keep runtime data outside a source repository":** choose a `--data-dir` that isn't inside a Git checkout.
- **An invalid `MACE_*` value:** `mace serve` names the variable. See [configuration](../reference/configuration.md).
- **Blank page in a source checkout:** run `npm ci && npm run build` in `frontend/`, then restart MACE.

## Browser and pairing

- **Pairing code refused:** a code works once, for ten minutes. Run `mace pair` again, with your `--data-dir` if you set one. After ten wrong codes in a minute, wait a minute.
- **"MACE is not running at this data directory":** `mace pair` needs the running service and the same data directory.
- **401 in the browser:** the browser isn't paired, or was disconnected. Pair it again.
- **403 "Unrecognized local Host":** you reached MACE through a proxy that MACE doesn't know. Start it with `--public-origin` set to the proxy's exact address. See [remote access](remote-access.md).

## Agents

- **Connection refused:** MACE isn't running, the port differs, or the agent runs somewhere else. `127.0.0.1` inside SSH, a container or a cloud agent means that environment, not your computer.
- **No browser opens to sign in:** use the client's **Authenticate** action or login command; saving the URL may not start sign-in. Remove any old `Authorization` header.
- **"Protected resource … does not match":** MACE runs with `--public-origin` but the client uses the loopback address. Use the public `https://…/mcp` endpoint in the client.
- **"Client was not registered with scope …":** the client registered earlier with fewer scopes than it now asks for. Remove its saved MACE sign-in and connect again (for example, clear authentication in `/mcp` in Claude Code, or `codex mcp logout mace`; for `mcp-remote`, delete its folder under `~/.mcp-auth/`).
- **"Invalid target":** use the exact endpoint from Settings as the URL, and don't switch between `localhost` and `127.0.0.1` during sign-in.
- **Only reading is offered at approval:** the client didn't request `mace:write` or `mace:vault`. Request the scopes and sign in again.
- **`FORBIDDEN` with `capability`:** the connection lacks it. Tick it under **Settings & agents → Agent connections → Access**.
- **`PROJECT_NOT_FOUND` for a project you can see:** the connection's project access excludes it.
- **401 after it worked:** the connection was revoked, its token expired, or a refresh token was reused. Connect again.
- **`RATE_LIMITED`:** wait `retry_after` seconds.
- **The agent doesn't use MACE:** ask it to, start a new session after changing configuration, or install the plugin skills. See [connect agents](connect-agents.md#help-agents-use-mace).

## Adding knowledge

- **"Configure an OpenAI key and synthesis model in Settings"** or **"Configure a synthesis provider":** choose a provider under **Settings & agents → Synthesis provider**, save, and test it. Agent sign-in doesn't give MACE model access.
- **`LIMIT_EXCEEDED`:** the input, request or quota is over a limit; the message says which. Split large documents, or raise the limit. See [limits](../reference/limits.md).
- **Scanned PDFs or images give no text:** check `tesseract --list-langs` lists `eng`. A service may not see your shell's `PATH`. Run `scripts/check-ocr.py` from a source checkout; it uses generated samples, no private files and no model.
- **`EXTRACTION_UNAVAILABLE`:** the converter sandbox is missing. Install `libseccomp2` on Linux; on macOS MACE needs `/usr/bin/sandbox-exec`. MACE won't convert files without it.
- **A warning that the kernel has no Landlock support:** the kernel is older than 5.13. Conversion still runs with network denial, but without file confinement.

## Vault

- **No approval page opens for a vault request:** check **Settings & agents → Vault requests**. MACE opens at most one page every 10 seconds; find other requests under **Vault**.

## Get help

- Search or open an [issue](https://github.com/mhl42/mace/issues). Include the MACE version (`mace --version`), your system, what you did and the relevant log lines. Remove tokens, keys and private content first.
- Report a security problem privately, as described in [SECURITY.md](../../SECURITY.md), never in a public issue.
