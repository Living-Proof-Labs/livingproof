# SPDX-License-Identifier: Apache-2.0
"""Generate release evidence from actual probes, retaining missing and failed cases."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
ARCH = {"x86_64": "amd64", "aarch64": "arm64"}[platform.machine()]
REQUIRED_PROBES = (
    ("root-image", "test_saved_container[-root]"),
    ("wheel-source", "test_wheel_source_and_plugin"),
)
DEBIAN_PROBES = (
    ("debian-12-slim", "test_debian_plugins[debian:12-slim]"),
    ("debian-13-slim", "test_debian_plugins[debian:13-slim]"),
    ("ubuntu-24.04", "test_debian_plugins[ubuntu:24.04]"),
)


def main(*, debian):
    output = ROOT / "artifacts" if debian else DIST
    stem = "debian-compatibility" if debian else "compatibility"
    probes = DEBIAN_PROBES if debian else REQUIRED_PROBES
    junit = ROOT / "artifacts" / ("installed-debian-tests.xml" if debian else "installed-tests.xml")
    failures = {case.attrib.get("name", "") for case in ET.parse(junit).iter("testcase")
                if case.find("failure") is not None or case.find("error") is not None}
    records = []
    for name, test in probes:
        path = DIST / "compatibility" / f"{name}.json"
        record = json.loads(path.read_text()) if path.exists() else {"probe": name}
        if test in failures:
            record["outcome"] = "FAIL"
        record.setdefault("outcome", "NOT_COMPLETED")
        records.append(record)
    if debian and any(record["outcome"] != "PASS" for record in records):
        raise ValueError("Every optional Debian install probe needs actual passing native evidence")
    output.mkdir(exist_ok=True)
    report = output / f"{stem}-{ARCH}"
    report.with_suffix(".json").write_text(json.dumps(
        {"schema_version": "1.0.0", "host_architecture": ARCH, "records": records}, indent=2) + "\n")
    title = "Optional Debian compatibility" if debian else "Installed Python compatibility"
    lines = [f"## {title}: {ARCH}", "",
             "| Actual runtime / probe | Python | Installation | Outcome | Evidence |",
             "| --- | --- | --- | --- | --- |"]
    for record in records:
        values = [record.get("os", {}).get("PRETTY_NAME", record.get("probe", "unknown")),
                  record.get("python", "unknown"), record.get("install_method", "not completed"),
                  record["outcome"], record.get("evidence", "not completed")]
        lines.append("| " + " | ".join(str(v).replace("|", "\\|") for v in values) + " |")
    text = "\n".join(lines) + "\n"
    report.with_suffix(".md").write_text(text)
    print(text)
    if not debian:
        assets = [DIST / f"image-{ARCH}.tar", DIST / f"development-image-{ARCH}.tar",
                  report.with_suffix(".json"), report.with_suffix(".md")]
        if ARCH == "amd64":
            assets += [*DIST.glob("*.whl"), *DIST.glob("livingproof-*.tar.gz")]
        with (DIST / f"SHA256SUMS-{ARCH}").open("w") as stream:
            for path in sorted(assets):
                if path.is_file():
                    with path.open("rb") as source:
                        checksum = hashlib.file_digest(source, "sha256").hexdigest()
                    stream.write(f"{checksum}  {path.name}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--debian", action="store_true")
    main(debian=parser.parse_args().debian)
