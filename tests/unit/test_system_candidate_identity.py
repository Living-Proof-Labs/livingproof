# SPDX-License-Identifier: Apache-2.0
"""Exercise the in-image identity check against real installed distribution metadata."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".github/actions/system-test"))
from installed_identity import verifier_version  # noqa: E402


@pytest.mark.parametrize("name,installed", [
    ("livingproof-common", "1.1.2"),
    ("livingproof-verifier", "11.4.0"),
    ("livingproof-common", "1.1.1"),
])
def test_installed_candidate_and_verifier_are_checked_independently(tmp_path, monkeypatch, name, installed):
    monkeypatch.syspath_prepend(str(tmp_path))
    for dist, ver in {"livingproof-verifier": "11.4.0", name: installed}.items():
        info = tmp_path / f"{dist.replace('-', '_')}-{ver}.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {dist}\nVersion: {ver}\n")
    expected = "11.4.0" if name == "livingproof-verifier" else "1.1.2"
    wheel = Path(f"{name.replace('-', '_')}-{expected}-py3-none-any.whl")
    receipt = {"installed": [{"name": name, "version": expected}]}
    if installed != expected:
        with pytest.raises(ValueError, match="Installed candidate identity"):
            verifier_version(wheel, receipt)
    else:
        assert verifier_version(wheel, receipt) == "11.4.0"
