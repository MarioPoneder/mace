#!/usr/bin/env python3
"""Kept for older instructions: the same as `mace install-service`."""

import sys

from mace.cli import main

if __name__ == "__main__":
    sys.argv[1:1] = ["install-service"]
    main()
