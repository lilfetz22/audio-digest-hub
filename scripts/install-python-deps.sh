#!/usr/bin/env bash
# Installs the Python dependencies for the audio pipeline in CI.
#
# Shared by daily-digest.yml, tts-on-demand.yml and tests.yml so the three
# cannot drift apart. Run from anywhere; it installs into the active Python.
#
# Torch is deliberately NOT pinned: this script exists so a new torch release
# is absorbed by fixing the cause of any breakage here, not by freezing an old
# version. The one known cause so far is handled below.
set -euo pipefail

cd "$(dirname "$0")/.."

# CPU-only torch first, so pip does not pull the ~2 GB CUDA build when it
# resolves requirements.txt. torchaudio is not installed: nothing in this repo
# or in kokoro imports it, and it is released on a different cadence from
# torch, so it only ever added version skew.
python -m pip install --quiet torch --index-url https://download.pytorch.org/whl/cpu
python -m pip install --quiet -r src/audiobooks/requirements.txt

# misaki[en] (pulled in by kokoro) installs spacy-curated-transformers and its
# curated-transformers/curated-tokenizers dependencies. Kokoro never uses
# them — it loads en_core_web_sm, a plain CPU pipeline — but spaCy imports
# every installed spaCy plugin whenever *any* pipeline loads. curated-
# transformers is unmaintained and decorates classes with @torch.jit.script
# at import time; torch 2.16 removed that, so loading Kokoro died with
#   AttributeError: module 'torch.jit' has no attribute 'script'
# (this is what silently skipped the 2026-12-16 audiobook). Removing the three
# unused packages makes the failure impossible regardless of torch version.
python -m pip uninstall -y --quiet \
  spacy-curated-transformers curated-transformers curated-tokenizers

# Fail here, in a minute, rather than 15 minutes into a run: loading every
# installed spaCy plugin is exactly the step that broke.
python - <<'PY'
import importlib.metadata as md

import spacy
import torch

for pkg in ("spacy-curated-transformers", "curated-transformers", "curated-tokenizers"):
    try:
        md.version(pkg)
    except md.PackageNotFoundError:
        continue
    raise SystemExit(f"{pkg} is still installed")

# Language.__init__ loads every installed spaCy plugin entry point (public API).
spacy.blank("en")
print(f"torch {torch.__version__}: spaCy plugins load cleanly")
PY
