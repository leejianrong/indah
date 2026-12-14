"""Real-torch tests (ADR-0055, IND-295). torch is never an indah dependency: these run only in
the `torch` workflow, which installs the CPU wheel, and are skipped everywhere else."""

import pytest

pytest.importorskip("torch")
