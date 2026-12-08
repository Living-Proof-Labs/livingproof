# SPDX-License-Identifier: Apache-2.0
"""Resolve the published root image for one successful Living Proof verification run.

The version is the stable tag at that run's commit. The manifest digest is the
root image recorded on the published GitHub release. A missing release job, or a
published release without one agreeing root digest, fails closed. A skipped
release returns nothing. There is no tag fallback and no ``latest`` image.
"""

import argparse
import os
import re
import subprocess

from tools.pypi_handoff import (
    PUBLIC_ASSETS,
    REPO,
    RUN,
    SHA,
    VERIFY,
    api,
    git,
    require,
    resolve_tag,
    trusted_run,
)

IMAGE_NAME = "ghcr.io/living-proof-labs/livingproof"
RELEASE_NAMES = {"release", "release / release"}
CONSUMPTION = {
    "registry-consumption (amd64, ubuntu-24.04)",
    "registry-consumption (arm64, ubuntu-24.04-arm)",
}
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
PULL = re.compile(
    r"docker pull --platform linux/(amd64|arm64) "
    + re.escape(IMAGE_NAME)
    + r"@(?P<digest>sha256:[0-9a-f]{64})"
)


def one_job(jobs, names, label):
    if isinstance(names, str):
        names = {names}
    found = [job for job in jobs if job.get("name") in names]
    require(len(found) == 1, f"Expected exactly one {label} job in the verification run")
    return found[0]


def attempt_of(job, run_id, attempt, sha, label):
    require(
        str(job.get("run_id")) == run_id
        and str(job.get("run_attempt")) == attempt
        and job.get("head_sha") == sha
        and job.get("status") == "completed",
        f"{label} job does not belong to the exact verification attempt",
    )
    return job.get("conclusion")


def succeeded(jobs, name, run_id, attempt, sha):
    job = one_job(jobs, name, name)
    conclusion = attempt_of(job, run_id, attempt, sha, name)
    require(conclusion == "success", f"{name} job did not succeed")


def root_image(body):
    """Return the root image pinned by the release's manifest digest."""
    require(isinstance(body, str) and body.strip(), "Release notes are missing")
    section = None
    found = {}
    for raw in body.splitlines():
        line = raw.strip()
        if line.startswith("### "):
            section = line[4:].strip()
            continue
        if section != "root":
            continue
        match = PULL.fullmatch(line)
        if line.startswith("docker pull "):
            require(match is not None, "Root image pull is not pinned by manifest digest")
            platform, digest = match.group(1), match.group("digest")
            previous = found.get(platform)
            require(previous in {None, digest}, "Root manifest digests disagree")
            found[platform] = digest
    require(
        set(found) == {"amd64", "arm64"},
        "Release notes do not name both root manifest digests",
    )
    digests = set(found.values())
    require(len(digests) == 1, "Root manifest digests disagree")
    return f"{IMAGE_NAME}@{digests.pop()}"


def resolve(run_id, attempt, sha, repo_id, request=api, command=git):
    """Return ``(image, version)``, or ``("", "")`` when that run published nothing."""
    require(
        RUN.fullmatch(run_id) and RUN.fullmatch(attempt) and SHA.fullmatch(sha),
        "Invalid release run, attempt or source",
    )
    path = f"actions/runs/{run_id}/attempts/{attempt}"
    run = request(path)
    trusted_run(run, run_id, repo_id, VERIFY, "push")
    require(
        str(run.get("run_attempt")) == attempt
        and run.get("head_sha") == sha
        and run.get("status") == "completed"
        and run.get("conclusion") == "success",
        "The exact verification attempt must have succeeded at the release source",
    )
    evidence = request(f"{path}/jobs?per_page=100")
    jobs = evidence["jobs"]
    require(evidence.get("total_count") == len(jobs), "Incomplete workflow job response")
    release = one_job(jobs, RELEASE_NAMES, "release")
    conclusion = attempt_of(release, run_id, attempt, sha, "Release")
    if conclusion == "skipped":
        return "", ""
    require(conclusion == "success", "Release job did not succeed")
    publish = one_job(jobs, "publish", "publish")
    conclusion = attempt_of(publish, run_id, attempt, sha, "Publish")
    if conclusion == "skipped":
        return "", ""
    require(conclusion == "success", "GitHub publish did not succeed")
    assets = [step for step in publish.get("steps") or [] if step.get("name") == PUBLIC_ASSETS]
    require(
        len(assets) == 1
        and assets[0].get("status") == "completed"
        and assets[0].get("conclusion") == "success",
        "The exact GitHub publish job did not verify public release assets",
    )
    succeeded(jobs, "manifest", run_id, attempt, sha)
    for name in sorted(CONSUMPTION):
        succeeded(jobs, name, run_id, attempt, sha)
    tag = resolve_tag(sha, command)
    version = tag[1:]
    require(VERSION.fullmatch(version) is not None, "Invalid release version")
    record = request(f"releases/tags/{tag}")
    require(record.get("tag_name") == tag, "Release tag does not match the verified source")
    require(record.get("draft") is False, "Refusing a draft release")
    require(record.get("prerelease") is False, "Refusing a prerelease")
    return root_image(record.get("body") or ""), version


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("resolve",))
    parser.parse_args()
    repo_id = os.environ["GITHUB_REPOSITORY_ID"]
    sha = os.environ["SOURCE_SHA"]
    try:
        require(
            os.environ.get("GITHUB_REPOSITORY") == REPO and RUN.fullmatch(repo_id),
            "Expected Living Proof repository identity",
        )
        image, version = resolve(
            os.environ["VERIFY_RUN_ID"], os.environ["VERIFY_RUN_ATTEMPT"], sha, repo_id
        )
        if not image:
            print("The completed Living Proof verification did not publish a release image.")
            return
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"image={image}\nversion={version}\n")
        print(f"published image: {image}")
    except (ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
