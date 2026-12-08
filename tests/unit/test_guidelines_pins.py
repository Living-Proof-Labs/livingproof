# SPDX-License-Identifier: Apache-2.0
"""Check collaboration-guidelines release tags and the release-action call.

The guidelines preset pin stays a full release tag. The release job calls
release-action ``semantic-release.yml``. Its ``workflow_call`` inputs and
outputs were read from that file at tag v1.4.6
(``Living-Proof-Labs/release-action/.github/workflows/semantic-release.yml``):
inputs ``dry-run``, ``draft-release``, ``expected-version``, ``expected-commit``;
outputs ``draft-created``, ``published``, ``version``, ``git-tag``, ``commit``,
``release-url``. Downstream jobs use ``draft-created``, ``version``, and
``git-tag``. These tests do not pin that tag, so a later release-action bump
still passes while the call stays inside this interface.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

REPO = "Living-Proof-Labs/collaboration-guidelines"
TAG = r"v(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
USES = re.compile(
    rf"^\s+uses:\s*{re.escape(REPO)}/\.github/workflows/"
    rf"(?P<file>[\w.-]+\.ya?ml)@(?P<ref>\S+)\s*$",
    re.MULTILINE,
)
PRESET = re.compile(rf"^github>{REPO}:(?:renovate-preset|renovate-batching/image)#(?P<ref>.+)$")
RELEASE_REPO = "Living-Proof-Labs/release-action"
RELEASE_USES = re.compile(
    rf"^\s+uses:\s*{re.escape(RELEASE_REPO)}/\.github/workflows/"
    rf"(?P<file>[\w.-]+\.ya?ml)@\S+\s*$",
    re.MULTILINE,
)
# workflow_call interface of release-action semantic-release.yml at v1.4.6.
DECLARED_INPUTS = {"dry-run", "draft-release", "expected-version", "expected-commit"}
DECLARED_OUTPUTS = {"draft-created", "published", "version", "git-tag", "release-url", "commit"}


def _root() -> Path:
    here = Path(__file__).resolve().parent
    for candidate in (here, *here.parents):
        if (candidate / "renovate.json").is_file():
            return candidate
    raise AssertionError("could not find the repository root (renovate.json)")


ROOT = _root()


def workflow_path() -> Path | None:
    for name in (".github/workflows/verify.yml", ".github/workflows/release.yml"):
        path = ROOT / name
        if path.is_file() and USES.search(path.read_text()):
            return path
    return None


def guideline_calls(text: str | None = None) -> dict[str, re.Match[str]]:
    path = workflow_path()
    if text is None:
        if path is None:
            return {}
        text = path.read_text()
    calls: dict[str, re.Match[str]] = {}
    for match in USES.finditer(text):
        headers = re.findall(r"^  ([A-Za-z0-9_-]+):\s*$", text[: match.start()], re.MULTILINE)
        assert headers, "expected a job name above the guidelines workflow call"
        calls[headers[-1]] = match
    return calls


def preset_refs(config: dict | None = None) -> list[str]:
    config = config or json.loads((ROOT / "renovate.json").read_text())
    return [m.group("ref") for m in map(PRESET.match, config.get("extends", [])) if m]


def pinned_versions(text: str | None = None, config: dict | None = None) -> set[str]:
    refs = set(preset_refs(config))
    if text is not None or workflow_path() is not None:
        refs |= {match.group("ref") for match in guideline_calls(text).values()}
    return refs


def _job_block(text: str, job: str) -> str:
    match = re.search(rf"^  {re.escape(job)}:\n", text, re.MULTILINE)
    assert match, f"job {job} not found"
    start = match.start()
    end = len(text)
    for later in re.finditer(r"^  [A-Za-z0-9_-]+:\s*$", text[match.end() :], re.MULTILINE):
        end = match.end() + later.start()
        break
    return text[start:end]


def _mapping(block: str, key: str, indent: int = 4) -> dict[str, str]:
    pad = " " * indent
    inner = " " * (indent + 2)
    found = re.search(rf"^{pad}{re.escape(key)}:\n((?:{inner}.*\n)*)", block, re.MULTILINE)
    if not found:
        return {}
    return dict(re.findall(rf"^{inner}([A-Za-z0-9_-]+):\s*(\S+)", found.group(1), re.MULTILINE))


def _verify_text() -> str:
    return (ROOT / ".github/workflows/verify.yml").read_text()


def _release_call(text: str) -> tuple[str, re.Match[str]]:
    calls: dict[str, re.Match[str]] = {}
    for match in RELEASE_USES.finditer(text):
        headers = re.findall(r"^  ([A-Za-z0-9_-]+):\s*$", text[: match.start()], re.MULTILINE)
        assert headers, "expected a job name above the release-action workflow call"
        calls[headers[-1]] = match
    assert len(calls) == 1, sorted(calls)
    name, match = next(iter(calls.items()))
    assert match.group("file") == "semantic-release.yml"
    return name, match


def _release_outputs(text: str, job: str) -> set[str]:
    return set(re.findall(rf"needs\.{re.escape(job)}\.outputs\.([\w-]+)", text))


def test_every_guidelines_pin_is_a_full_release_tag():
    refs = pinned_versions()
    assert refs, "expected a Renovate preset pin and/or a release workflow call"
    for ref in refs:
        assert re.fullmatch(TAG, ref), f"{ref} is not a full vX.Y.Z release tag"


def test_release_job_passes_only_declared_inputs():
    text = _verify_text()
    name, _match = _release_call(text)
    passed = set(_mapping(_job_block(text, name), "with"))
    assert passed <= DECLARED_INPUTS, sorted(passed - DECLARED_INPUTS)
    assert "draft-release" in passed


def test_release_job_requests_contents_write():
    text = _verify_text()
    name, _match = _release_call(text)
    assert _mapping(_job_block(text, name), "permissions").get("contents") == "write"


def test_downstream_jobs_use_declared_release_outputs():
    text = _verify_text()
    name, _match = _release_call(text)
    used = _release_outputs(text, name)
    assert used <= DECLARED_OUTPUTS, sorted(used - DECLARED_OUTPUTS)
    assert {"draft-created", "version", "git-tag"} <= used


def test_an_unknown_release_output_is_reported():
    text = _verify_text()
    name, _match = _release_call(text)
    mutated = text + f"\n# needs.{name}.outputs.tag\n"
    found = _release_outputs(mutated, name)
    assert "tag" in found
    assert found - DECLARED_OUTPUTS >= {"tag"}
