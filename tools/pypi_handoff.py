# SPDX-License-Identifier: Apache-2.0
"""Bind the sender and receiver to an exact completed Living Proof GitHub release run."""

import argparse
import json
import os
import re
import subprocess

REPO = "Living-Proof-Labs/livingproof"
VERIFY = ".github/workflows/verify.yml"
RELAY = ".github/workflows/dispatch-pypi.yml"
STABLE = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
LAST_PRE_AUTOMATION = (2, 2, 7)
PUBLIC_ASSETS = "Attach assets, publish draft release, and verify public downloads"
CONSUMER = {
    "consume-public (amd64, ubuntu-24.04)",
    "consume-public (arm64, ubuntu-24.04-arm)",
}
SHA = re.compile(r"[0-9a-f]{40}")
RUN = re.compile(r"[1-9][0-9]{0,19}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def eligible(tag):
    if len(tag) > 64:
        return False
    match = STABLE.fullmatch(tag)
    return bool(match and tuple(map(int, match.groups())) > LAST_PRE_AUTOMATION)


def api(path):
    return json.loads(
        subprocess.check_output(["gh", "api", f"repos/{REPO}/{path}"], text=True, timeout=30)
    )


def git(*args):
    return subprocess.check_output(["git", *args], text=True, timeout=30).strip()


def trusted_run(run, run_id, repo_id, path, event):
    require(
        str(run.get("id")) == run_id
        and run.get("path") == path
        and run.get("event") == event
        and run.get("head_branch") == "main"
        and run.get("head_repository", {}).get("full_name") == REPO
        and str(run.get("head_repository", {}).get("id")) == repo_id,
        "Expected the exact first-party main workflow run",
    )


def verify_publisher(run_id, attempt, sha, repo_id, request=api):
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
    require(evidence["total_count"] == len(jobs), "Incomplete workflow job response")
    publishers = [job for job in jobs if job.get("name") == "publish"]
    require(
        len(publishers) == 1 and publishers[0].get("status") == "completed",
        "Expected exactly one completed GitHub publish job",
    )
    conclusion = publishers[0].get("conclusion")
    require(conclusion in {"success", "skipped"}, "GitHub publish did not succeed")
    if conclusion == "skipped":
        return False
    require(
        str(publishers[0].get("run_id")) == run_id
        and str(publishers[0].get("run_attempt")) == attempt
        and publishers[0].get("head_sha") == sha,
        "GitHub publish job does not belong to the exact release attempt",
    )
    assets = [step for step in publishers[0]["steps"] if step.get("name") == PUBLIC_ASSETS]
    require(
        len(assets) == 1 and assets[0].get("status") == "completed"
        and assets[0].get("conclusion") == "success",
        "The exact GitHub publish job did not verify public release assets",
    )
    consumers = [job for job in jobs if job.get("name") in CONSUMER]
    require(
        len(consumers) == len(CONSUMER) and {job["name"] for job in consumers} == CONSUMER
        and all(job.get("status") == "completed" and job.get("conclusion") == "success"
                and job.get("head_sha") == sha and str(job.get("run_id")) == run_id
                and str(job.get("run_attempt")) == attempt for job in consumers),
        "Both native public consumer jobs must succeed in the exact release attempt",
    )
    return True


def resolve_tag(sha, command=git):
    command("merge-base", "--is-ancestor", sha, "HEAD")
    choices = [
        tag
        for tag in command("tag", "--points-at", sha).splitlines()
        if STABLE.fullmatch(tag) and len(tag) <= 64 and tag != "v0.0.0"
    ]
    require(len(choices) == 1, "Expected one stable release tag at the verified source")
    tag = choices[0]
    require(
        command("rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}") == sha,
        "Release tag points to a different source",
    )
    return tag


def source_enrolled(sha, command=git):
    # Prevent a verification run queued before enrollment from becoming eligible
    # if it finishes after the relay is installed on protected main.
    return command("ls-tree", "--name-only", sha, "--", RELAY) == RELAY


def discover(run_id, attempt, sha, repo_id, request=api, command=git):
    if not verify_publisher(run_id, attempt, sha, repo_id, request):
        return ""
    tag = resolve_tag(sha, command)
    return tag if eligible(tag) and source_enrolled(sha, command) else ""


def authenticate(relay_id, tag, sha, repo_id, request=api, command=git):
    require(
        RUN.fullmatch(relay_id)
        and SHA.fullmatch(sha)
        and eligible(tag),
        "Invalid published release identity",
    )
    relay = request(f"actions/runs/{relay_id}")
    trusted_run(relay, relay_id, repo_id, RELAY, "workflow_run")
    matched = re.fullmatch(
        rf"Living Proof PyPI handoff @ {sha} "
        rf"\(release verification ({RUN.pattern}) attempt ({RUN.pattern})\)",
        relay.get("display_title", ""),
    )
    require(matched, "Dispatch does not name the same source, verification run and attempt")
    # The dispatch job itself might still be returning the GitHub receipt.
    # Independently require the original producer attempt's terminal success and publish.
    require(
        verify_publisher(matched[1], matched[2], sha, repo_id, request),
        "GitHub publication was skipped for the claimed release",
    )
    require(resolve_tag(sha, command) == tag, "Dispatch names the wrong release tag")
    require(source_enrolled(sha, command), "Release source predates the automatic PyPI relay")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("discover", "authenticate"))
    args = parser.parse_args()
    repo_id = os.environ["GITHUB_REPOSITORY_ID"]
    sha = os.environ["SOURCE_SHA"]
    try:
        require(
            os.environ.get("GITHUB_REPOSITORY") == REPO and RUN.fullmatch(repo_id),
            "Expected Living Proof repository identity",
        )
        if args.operation == "discover":
            tag = discover(
                os.environ["VERIFY_RUN_ID"], os.environ["VERIFY_RUN_ATTEMPT"], sha, repo_id
            )
            if tag:
                with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                    output.write(f"tag={tag}\n")
            else:
                print("The completed Living Proof verification did not create an eligible release.")
        else:
            authenticate(os.environ["RELEASE_RUN_ID"], os.environ["TAG"], sha, repo_id)
    except (ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
