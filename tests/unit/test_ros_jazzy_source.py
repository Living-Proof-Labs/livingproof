from pathlib import Path

ROOT = Path(__file__).parents[2]


def test_ros_jazzy_source_is_cloudsmith_and_scoped() -> None:
    source = (ROOT / "docker" / "ros-jazzy.sources").read_text()
    assert "https://dl.cloudsmith.io/public/living-proof-labs/ros-jazzy/deb/ubuntu" in source
    assert "Suites: noble" in source
    assert "Architectures: amd64 arm64" in source
    assert "Signed-By: /usr/share/keyrings/living-proof-labs-ros-jazzy.asc" in source
    assert "Enabled: no" in source


def test_ros_key_is_pinned_and_not_global() -> None:
    script = (ROOT / "docker" / "install-ros-jazzy-source.py").read_text()
    assert "gpg.217CDA1BD5802119.key" in script
    assert "32B4068A26E6D30FB359D9A9217CDA1BD5802119" in script
    assert "usr/share/keyrings" in script
    assert "trusted.gpg" not in script
