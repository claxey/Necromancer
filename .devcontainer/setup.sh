#!/usr/bin/env bash
# Runs once when the Codespace is created.
set -euo pipefail

python -m pip install --upgrade pip
# CPU-only PyTorch first: the default Linux wheel pulls in several GB of CUDA libraries
# that a Codespace can't use.
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
python -m pip install -e ".[dev]"

# Build a ready-to-resurrect demo workspace from the bundled Python 2 fixture.
python scripts/make_demo_workspace.py

echo
echo "Necromancer is installed. Try:"
echo "  necromancer --help"
echo "  necromancer resurrect workspaces/demo__py2_failing_repo --no-llm"
