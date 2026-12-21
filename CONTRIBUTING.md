# Contributing to MACE

Thanks for helping. Bug reports, fixes, docs and ideas are all welcome. To report a security problem, follow [SECURITY.md](SECURITY.md) instead of opening an issue.

By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).

## Before you start

- **Bugs and ideas:** open an issue with the templates provided. For a larger change, describe it in an issue first, so we can agree on the approach before you write code.
- **Design:** [spec.md](spec.md) records how MACE is meant to work and why. A change that alters a decision there should update it.

## Set up

You need Linux or macOS, Python 3.11 or later, Node.js 22, and Tesseract with English language data.

```bash
# macOS
brew install python@3.14 node@22 tesseract
python3.14 -m venv .venv

# Ubuntu or Debian
sudo apt-get install python3-venv tesseract-ocr tesseract-ocr-eng libseccomp2
python3 -m venv .venv
```

Then, from the repository:

```bash
.venv/bin/pip install --require-hashes -r requirements.lock
.venv/bin/pip install --no-deps --no-build-isolation -e .
(cd frontend && npm ci && npm run build && npx playwright install chromium)
.venv/bin/mace serve --data-dir /tmp/mace-dev
```

Open http://127.0.0.1:7820 and enter the pairing code the service prints. Keep development data outside the repository; MACE refuses a data directory inside a Git repository.

## Checks

Run every check, in the order CI runs them, before you open a pull request:

```bash
./scripts/check.sh                 # MACE_SKIP_OCR=1 ./scripts/check.sh without Tesseract
```

It runs ruff (lint and format), the Python tests, the OCR check, Prettier, the frontend build, the Playwright browser tests, and the package build. While you work, run parts of it:

```bash
.venv/bin/ruff check src tests scripts && .venv/bin/ruff format src tests scripts
.venv/bin/pytest -q tests/test_upload.py          # one file; drop the path for all
(cd frontend && npm run build && npm run test:e2e)  # browser tests against tests/browser_server.py
```

The tests use a mock synthesis provider. No check calls a real model or needs an API key.

## Pull requests

1. Branch from `main`. Keep each pull request to one change, small enough to review in one sitting.
2. Add or update tests for the behaviour you change, and update the docs:
   - user-facing behaviour in [`docs/`](docs/README.md);
   - a new or changed MCP tool: regenerate the tool reference with `.venv/bin/python scripts/gen_mcp_reference.py`, and update the agent skills in `plugins/mace/skills/` if they mention it;
   - a notable change: a line under **Unreleased** in [CHANGELOG.md](CHANGELOG.md).
3. Write commit messages that say what changed and why, in the imperative ("Let agents send a local file"). Explain the reason in the body when it isn't obvious.
4. Open the pull request with the template. A quick CI check runs on Linux.

`main` is protected by a merge queue. When the quick check passes, the pull request joins the queue, which tests it together with `main` on Linux and macOS and merges it only if the required **CI ok** check passes. Never merge `main` into your branch by hand; the queue does it. See [Releasing](docs/development/releasing.md) for how CI, dependencies and releases work.

## Code style

- Python: ruff decides formatting and lint. Prefer clear names and a short comment that says *why* over a long one that says *what*.
- TypeScript: Prettier decides formatting.
- Errors that reach users or agents are `MaceError`s with a code and a plain message that says what to do.
- Keep it generic: MACE runs on many people's machines, so no paths, hosts or names from your own setup in code, tests or docs.

## Docs style

One purpose per page, short sentences, the task first, commands that can be copied and run. Link to the reference instead of repeating it. See the [docs index](docs/README.md).

## License

By contributing, you agree that your contributions are licensed under the project's [license](LICENSE).
