#!/usr/bin/env bash
# Every check, in the order CI runs them. Run it before opening a pull request.
# MACE_SKIP_OCR=1 skips the Tesseract check, for machines without Tesseract.
set -euo pipefail
cd "$(dirname "$0")/.."
.venv/bin/ruff check src tests scripts
.venv/bin/ruff format --check src tests scripts
.venv/bin/pytest -q
if [ "${MACE_SKIP_OCR:-}" = 1 ]; then
  echo "Skipping the OCR check (MACE_SKIP_OCR=1)."
else
  .venv/bin/python scripts/check-ocr.py
fi
(
  cd frontend
  npm ci --no-audit --no-fund
  # CI machines start without a browser; local machines keep theirs.
  if [ -n "${CI:-}" ]; then npx playwright install --with-deps chromium; fi
  npm run format:check
  npm run build
  npm run test:e2e
)
rm -rf dist build
.venv/bin/python -m build --no-isolation
.venv/bin/python scripts/check-package.py
