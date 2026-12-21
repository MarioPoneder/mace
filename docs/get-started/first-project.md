# Your first project

This page takes you from a fresh install to an agent answering from your own knowledge. It assumes MACE is [installed](install.md) and running.

## 1. Pair your browser

Open <http://127.0.0.1:7820> and enter the pairing code that `mace serve` printed. For a new code, run `mace pair` on the same computer (with the same `--data-dir`, if you set one). A code works once, for ten minutes.

Type the code yourself and never give it to an agent: pairing makes this browser the owner. The browser stays paired across restarts; **Disconnect this browser** in Settings forgets it.

## 2. Choose a synthesis model

Reading, searching, editing and exporting work without a model. To turn sources into pages, open **Settings & agents → Synthesis provider** and choose one:

- **OpenAI** or **Anthropic**: enter an API key and pick a model.
- **A local server** such as LM Studio or Ollama: enter its OpenAI-compatible URL and pick a model.

Save, then select **Test saved connection**. With a hosted provider, the test makes a small billable request.

## 3. Create a project

Select **New project**, give it a name and a short description, and select **Create project**. A project is one knowledge base, such as a client, a product or a team. Agents see the description when they choose where to look, so say what belongs there.

## 4. Add knowledge

Open **Add knowledge** in the project and do one of these:

- Drop or choose files: PDF, Word, Excel, PowerPoint, HTML, Markdown, text, images and more.
- Paste text and select **Synthesize text**.
- Enter public URLs under **Capture public URLs**.

MACE keeps each file as a source, then writes or updates cited pages. Some changes wait for you under **Reviews**. See [add knowledge](../guides/add-knowledge.md) and [reviews](../guides/reviews.md).

### Browse what MACE wrote

Each project's pages are listed by topic folder, with search and tag filters. A page shows how much of it cites evidence, its sources and its history. **Graph** draws the pages and the links between them, in 2D or 3D.

## 5. Connect an agent

In Claude Code:

```text
/plugin marketplace add mhl42/mace
/plugin install mace@mace
```

Keep the suggested address, `http://127.0.0.1:7820/mcp`. Then run `/mcp`, pick MACE and sign in. MACE opens an approval page in your browser: choose what the agent may do and which projects it may see, then select **Allow access**.

For other agents, see [connect agents](../guides/connect-agents.md).

## 6. Ask

Ask the agent something your sources answer, for example: "What does MACE say about our deployment process?" It searches MACE and cites the pages it used.

## Next steps

- [How MACE works](../concepts/how-it-works.md)
- [Use MACE from other devices](../guides/remote-access.md)
- [Back up your data](../guides/backups-and-upgrades.md)
