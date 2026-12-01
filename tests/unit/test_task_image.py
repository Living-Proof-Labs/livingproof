# SPDX-License-Identifier: Apache-2.0
"""The development tool copy preserves platform selection and runtime isolation."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_task_uses_pinned_platform_selected_tooling_image():
    dockerfile = (ROOT / 'Dockerfile').read_text()
    source = next(line for line in dockerfile.splitlines() if line.endswith(' AS task-tools'))
    assert source.startswith('FROM ghcr.io/living-proof-labs/collaboration-guidelines/tooling:v')
    digest = source.split('@sha256:', 1)[1].split()[0]
    assert len(digest) == 64 and all(c in '0123456789abcdef' for c in digest)
    assert '--platform' not in source  # BuildKit selects the target's native architecture.
    development = dockerfile.split('FROM python-base AS development', 1)[1].split('FROM python-base AS runtime', 1)[0]
    assert 'COPY --from=task-tools /usr/local/bin/task /usr/local/bin/task' in development
    assert 'TASK_VERSION' not in dockerfile
    assert 'github.com/go-task/task/releases' not in dockerfile
    assert 'task-tools' not in dockerfile.split('FROM python-base AS runtime', 1)[1]
