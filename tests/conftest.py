"""Shared pytest fixtures. Adds repo root to sys.path so tests can import scripts.*."""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# The developer's git and proxy settings stay out of the tests. In a linked worktree git exports
# GIT_DIR to hooks, aliases and `rebase --exec`; it overrides -C, so a fixture would commit to the
# developer's branch. A global config may sign commits, and a proxy may take requests to 127.0.0.1.
for key in list(os.environ):
    if key.startswith("GIT_") or key.lower().endswith("_proxy"):
        del os.environ[key]
os.environ["GIT_CONFIG_GLOBAL"] = "/dev/null"  # git's own value for no file, also on Windows
