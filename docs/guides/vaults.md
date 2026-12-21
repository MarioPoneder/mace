# Vaults for confidential documents

A **vault** stores documents such as passports and certificates encrypted in your browser. The MACE server can't read them, and agents get nothing from a vault unless you unlock it and approve each request. Vault files never enter projects, synthesis, search or exports.

## Create a vault

1. Open **Vault** in the sidebar and choose **New vault**.
2. Give it a name and a passphrase of at least 12 characters.
3. Save the **recovery key** it shows somewhere apart from MACE and its backups.

Nobody can reset a lost passphrase without the recovery key, not MACE and not an agent.

You can have up to 32 vaults, each with its own passphrase, recovery key and documents. Switching vaults locks the previous one. **Manage vault** renames a vault or, once unlocked, deletes it. Vault names are visible while locked, so keep confidential details out of them.

A vault locks after five minutes without activity, when its tab is hidden, on reload, or when you leave the screen.

## Add a document

1. Unlock the vault, choose a file, and optionally add a title and tags.
2. Leave **Extract fields with the configured model** on to have fields suggested, then choose **Extract fields and review**. PDFs use their text, with OCR for scans; images use OCR.
3. Check the suggested fields (`name=value`, one per line), such as `passport_number`, `full_name` or `expiry_date`. Suggestions can be wrong.
4. Choose **Encrypt and save document**. Nothing is stored before this step.

Extraction sends the document's text, not the file, to the synthesis provider in **Settings & agents**; a hosted provider bills for it. To keep the text away from any model, turn extraction off and type the fields yourself.

Each vault holds up to 200 documents of up to 20 MiB each. Other limits are in [Limits](../reference/limits.md).

## Let an agent use a document

Agents need a connection with the **vault** capability (OAuth scope `mace:vault`). No tool lists vaults or documents.

1. The agent calls `request_vault_access` with a purpose and either `fields` (such as `full_name`, `passport_number`) or `mode: "document"` for the whole file. It may name a `vault_name` you gave it.
2. MACE opens the approval page in your default browser itself, at most once every 10 seconds. It never gives the agent a link. The sidebar's **Vault** count and **Vault → Agent access requests** list waiting requests too.
3. On the approval page, choose the vault and document, unlock it, check exactly what will be shared, and approve or deny.
4. The agent collects the answer once with `collect_vault_response`.

> **Never type a vault passphrase or recovery key on a page that an agent opened or linked.** Before you type a secret, check that the address bar shows your MACE address.

Requests expire after five minutes; an approved answer can be collected once, within 60 seconds. A vault name that doesn't exist looks like any pending request to the agent, so it can't probe your vault names. Turn off automatic opening under **Settings & agents → Vault requests**. The page can't open on its own with the Linux systemd service or without a display; open **Vault** yourself there.

What you share can stay in the agent's conversation, logs or provider; revoking the connection can't take it back.

### Let an agent store a document

An agent can extract the fields itself and call `request_vault_import` with the file and fields. MACE opens **Review document import**. Pick the vault, unlock it, check the fields and choose **Encrypt and save to vault**. MACE makes no model call for this. The agent gets a receipt, without the file or fields, from `collect_vault_response`.

Tool details: [MCP tools](../reference/mcp-tools.md). Error codes: [Errors](../reference/errors.md).

## Back up and restore a vault

- **Encrypted backup and restore** downloads the selected vault as `mace-vault-<name>.encrypted.json`. Each vault needs its own backup, and its passphrase or recovery key to open it.
- To restore, select the vault, choose the backup and confirm the replacement. To restore it as another vault, create a **New vault** first and restore into it.
- A data-directory backup includes every vault, still encrypted. Project exports include none.

Unlocking with the recovery key lets you set a new passphrase; the recovery key stays valid, and older backups keep their old passphrase. There is no way to change a recovery key: if it leaks, create a new vault and move the documents.

Deleting a document or vault removes the current copy. Backups, downloads and anything already shared are not affected.

How the encryption works, and its limits, is in [Security](../concepts/security.md).
