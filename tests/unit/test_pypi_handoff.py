# SPDX-License-Identifier: Apache-2.0
"""No-network tests for the binding between the GitHub release and its PyPI run."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "tools"))

import pypi_handoff as handoff

SHA = "a" * 40
REPO_ID = "1463868453"
VERIFY_ID = "456"
ATTEMPT = "1"
VERIFY_PATH = f"actions/runs/{VERIFY_ID}/attempts/{ATTEMPT}"
VERIFY_JOBS = f"{VERIFY_PATH}/jobs?per_page=100"
RELAY_ID = "789"
TAG = "v2.2.8"


class TestHandoff(unittest.TestCase):
    def setUp(self):
        def run(run_id, path, event):
            return {
                "id": int(run_id),
                "head_sha": SHA,
                "head_branch": "main",
                "head_repository": {"full_name": handoff.REPO, "id": int(REPO_ID)},
                "path": path,
                "event": event,
                "status": "completed",
                "conclusion": "success",
            }

        self.verify = run(VERIFY_ID, handoff.VERIFY, "push")
        self.verify["run_attempt"] = int(ATTEMPT)
        self.relay = run(RELAY_ID, handoff.RELAY, "workflow_run")
        self.relay["display_title"] = (
            f"Living Proof PyPI handoff @ {SHA} "
            f"(release verification {VERIFY_ID} attempt {ATTEMPT})"
        )
        self.jobs = {
            "total_count": 1,
            "jobs": [{
                "name": "publish", "status": "completed", "conclusion": "success",
                "run_id": int(VERIFY_ID), "run_attempt": int(ATTEMPT), "head_sha": SHA,
                "steps": [{"name": handoff.PUBLIC_ASSETS, "status": "completed",
                           "conclusion": "success"}],
            }],
        }
        for name in sorted(handoff.CONSUMER):
            self.jobs["jobs"].append({
                "name": name, "status": "completed", "conclusion": "success",
                "run_id": int(VERIFY_ID), "run_attempt": int(ATTEMPT), "head_sha": SHA,
            })
        self.jobs["total_count"] = len(self.jobs["jobs"])
        self.later_verify = {**self.verify, "run_attempt": 2}
        self.later_jobs = {**self.jobs, "jobs": [self.jobs["jobs"][0].copy()]}
        self.tags = TAG
        self.relay_on_source = handoff.RELAY
        self.calls = []

    def api(self, path):
        self.calls.append(path)
        return {
            VERIFY_PATH: self.verify,
            VERIFY_JOBS: self.jobs,
            f"actions/runs/{RELAY_ID}": self.relay,
            f"actions/runs/{VERIFY_ID}": self.later_verify,
            f"actions/runs/{VERIFY_ID}/jobs?filter=latest&per_page=100": self.later_jobs,
        }[path]

    def git(self, *args):
        if args == ("merge-base", "--is-ancestor", SHA, "HEAD"):
            return ""
        if args == ("ls-tree", "--name-only", SHA, "--", handoff.RELAY):
            return self.relay_on_source
        if args == ("tag", "--points-at", SHA):
            return self.tags
        self.assertEqual(args, ("rev-parse", "--verify", f"refs/tags/{self.tags}^{{commit}}"))
        return SHA

    def verify_receiver(self, tag=TAG):
        return handoff.authenticate(RELAY_ID, tag, SHA, REPO_ID, self.api, self.git)

    def discover(self):
        return handoff.discover(VERIFY_ID, ATTEMPT, SHA, REPO_ID, self.api, self.git)

    def test_success_is_bound_to_an_exact_completed_publish(self):
        self.assertEqual(self.discover(), TAG)
        self.relay.update(status="in_progress", conclusion=None)
        self.verify_receiver()
        self.assertIn(VERIFY_JOBS, self.calls)

    def test_successful_verify_with_no_release_does_not_queue(self):
        self.jobs["jobs"][0]["conclusion"] = "skipped"
        self.assertEqual(self.discover(), "")
        with self.assertRaisesRegex(ValueError, "publication was skipped"):
            self.verify_receiver()

    def test_receiver_checks_terminal_success_independently_of_the_relay(self):
        for invalid in (
            {"status": "in_progress", "conclusion": None},
            {"conclusion": "failure"},
            {"head_sha": "b" * 40},
            {"run_attempt": 2},
            {"event": "pull_request"},
            {"head_repository": {"full_name": "Fork/common", "id": int(REPO_ID)}},
            {"path": ".github/workflows/unrelated.yml"},
        ):
            with self.subTest(invalid=invalid):
                original = self.verify.copy()
                self.verify.update(invalid)
                with self.assertRaises(ValueError):
                    self.verify_receiver()
                self.verify = original

    def test_retry_still_accepts_original_success_after_later_failure(self):
        self.later_verify["conclusion"] = "failure"
        self.later_jobs["jobs"][0]["conclusion"] = "failure"
        self.verify_receiver()
        self.assertEqual(self.calls, [f"actions/runs/{RELAY_ID}", VERIFY_PATH, VERIFY_JOBS])

    def test_retry_refuses_original_failure_even_after_later_success(self):
        self.verify["conclusion"] = "failure"
        with self.assertRaisesRegex(ValueError, "exact verification attempt"):
            self.verify_receiver()
        self.assertEqual(self.calls, [f"actions/runs/{RELAY_ID}", VERIFY_PATH])

    def test_receiver_refuses_an_unrelated_relay(self):
        for invalid in (
            {"event": "push"},
            {"path": handoff.VERIFY},
            {"display_title": f"Living Proof PyPI handoff @ {SHA} (release verification {VERIFY_ID})"},
            {
                "display_title": f"Living Proof PyPI handoff @ {'b' * 40} "
                f"(release verification {VERIFY_ID} attempt {ATTEMPT})",
            },
            {"head_repository": {"full_name": handoff.REPO, "id": 56}},
        ):
            with self.subTest(invalid=invalid):
                original = self.relay.copy()
                self.relay.update(invalid)
                with self.assertRaises(ValueError):
                    self.verify_receiver()
                self.relay = original

    def test_receiver_refuses_bad_tag_and_ambiguous_source_tags(self):
        with self.assertRaisesRegex(ValueError, "wrong release tag"):
            self.verify_receiver("v2.2.9")
        with self.assertRaisesRegex(ValueError, "Invalid published release"):
            self.verify_receiver("v2.2.8-rc.1")
        self.tags = f"{TAG}\nv2.2.9"
        with self.assertRaisesRegex(ValueError, "one stable release tag"):
            self.verify_receiver()

    def test_historical_releases_are_not_backfilled_or_republished(self):
        for tag in ("v2.2.5", "v2.2.6", "v2.2.7"):
            with self.subTest(tag=tag):
                self.tags = tag
                self.assertEqual(self.discover(), "")
                with self.assertRaisesRegex(ValueError, "Invalid published release"):
                    self.verify_receiver(tag)

    def test_main_verification_started_before_enrollment_cannot_backfill(self):
        self.relay_on_source = ""
        self.assertEqual(self.discover(), "")
        with self.assertRaisesRegex(ValueError, "predates"):
            self.verify_receiver()

    def test_asset_proof_has_to_belong_to_that_job_and_attempt(self):
        job = self.jobs["jobs"][0]
        for invalid in ({"run_attempt": 2}, {"head_sha": "b" * 40}, {"run_id": 9},
                        {"steps": []}, {"steps": [{**job["steps"][0], "conclusion": "skipped"}]}):
            with self.subTest(invalid=invalid):
                self.jobs["jobs"][0] = {**job, **invalid}
                with self.assertRaises(ValueError):
                    self.verify_receiver()

    def test_receiver_requires_both_native_architectures_of_exact_attempt(self):
        original = self.jobs["jobs"]
        for jobs in (original[:2], [*original[:2], original[1]],
                     [*original[:2], {**original[2], "conclusion": "failure"}],
                     [*original[:2], {**original[2], "run_attempt": 2}],
                     [*original[:2], {**original[2], "head_sha": "d" * 40}]):
            with self.subTest(jobs=jobs):
                self.jobs["jobs"] = jobs
                self.jobs["total_count"] = len(jobs)
                with self.assertRaisesRegex(ValueError, "Both native public consumer jobs"):
                    self.verify_receiver()

    def test_receiver_refuses_missing_or_incomplete_publish_jobs(self):
        for jobs in (
            {"total_count": 0, "jobs": []},
            {"total_count": 2, "jobs": self.jobs["jobs"]},
            {"total_count": 1, "jobs": [{"name": "publish", "status": "in_progress"}]},
        ):
            with self.subTest(jobs=jobs):
                self.jobs = jobs
                with self.assertRaises(ValueError):
                    self.verify_receiver()


if __name__ == "__main__":
    unittest.main()
