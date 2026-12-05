# SPDX-License-Identifier: Apache-2.0
"""Execute the workflow's real freshness gate against a local stand-in for the GitHub API.

The manual is built from the release tag, so a deployment is stale only when a newer
release has been published. Main moving during the release run must not skip it (#209).
"""
import json
import os
from pathlib import Path
import re
import subprocess
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import yaml

import pytest

WORKFLOW = Path(__file__).resolve().parents[2] / '.github/workflows/verify.yml'
REPOSITORY = 'Living-Proof-Labs/livingproof'
LATEST_PATH = f'/repos/{REPOSITORY}/releases/latest'
SHA = 'b' * 40  # The run's commit; main has since moved on to another one.


def documentation_job():
    return WORKFLOW.read_text().split('  documentation:\n', 1)[1].split('  release-boundary:\n', 1)[0]


def release(tag, draft=False, prerelease=False):
    return {'tag_name': tag, 'draft': draft, 'prerelease': prerelease}


class GitHub:
    """Records every request path and answers the latest-release lookup."""

    def __init__(self, status, body):
        self.requests, self.headers = [], []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.requests.append(self.path)
                outer.headers.append(self.headers.get('Authorization'))
                payload = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status if self.path == LATEST_PATH else 404)
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(('127.0.0.1', 0), Handler)
        self.url = 'http://127.0.0.1:%d' % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def gate(tmp_path, status=200, body=None, tag='v2.7.6', ref='refs/heads/main'):
    job = yaml.safe_load(WORKFLOW.read_text())['jobs']['documentation']
    script = next(step['run'] for step in job['steps'] if step.get('id') == 'freshness')
    api = GitHub(status, body)
    try:
        output, summary = tmp_path / 'output', tmp_path / 'summary'
        env = {**os.environ, 'GITHUB_SHA': SHA, 'GITHUB_REPOSITORY': REPOSITORY,
               'GITHUB_REF': ref, 'GITHUB_API_URL': api.url, 'GH_TOKEN': 'workflow-token',
               'GITHUB_OUTPUT': str(output), 'GITHUB_STEP_SUMMARY': str(summary)}
        if tag is None:
            env.pop('RELEASE_TAG', None)
        else:
            env['RELEASE_TAG'] = tag
        result = subprocess.run(['bash', '-c', textwrap.dedent(script)],
                                capture_output=True, text=True, env=env)
    finally:
        api.close()
    return result, output, summary, api


@pytest.mark.parametrize('latest,expected', [
    ('v2.7.6', 'true'),    # The newest release deploys even though main moved on.
    ('v2.7.5', 'true'),    # A lagging "latest" index never blocks the release just published.
    ('v2.7.7', 'false'),   # A newer release deploys its own manual and must not be replaced.
    ('v2.8.0', 'false'),
    ('v3.0.0', 'false'),
    ('v2.7.10', 'false'),  # Numeric, not lexical, comparison.
])
def test_release_deploys_unless_a_newer_release_is_published(tmp_path, latest, expected):
    result, output, summary, api = gate(tmp_path, body=release(latest))
    assert result.returncode == 0, result.stderr
    assert output.read_text() == f'current={expected}\n'
    if expected == 'false':
        assert f'Skipping superseded documentation v2.7.6; {latest} is the latest' in summary.read_text()
    else:
        assert not summary.exists()


def test_main_moving_during_the_run_never_skips_the_release(tmp_path):
    """Only the latest published release is consulted, never the current head of main."""
    result, output, _, api = gate(tmp_path, body=release('v2.7.6'))
    assert result.returncode == 0, result.stderr
    assert output.read_text() == 'current=true\n'
    assert api.requests == [LATEST_PATH]
    assert api.headers == ['Bearer workflow-token']


@pytest.mark.parametrize('status,body,tag,ref', [
    (404, {'message': 'Not Found'}, 'v2.7.6', 'refs/heads/main'),
    (500, {'message': 'oops'}, 'v2.7.6', 'refs/heads/main'),
    (200, b'not json', 'v2.7.6', 'refs/heads/main'),
    (200, ['v2.7.6'], 'v2.7.6', 'refs/heads/main'),
    (200, {}, 'v2.7.6', 'refs/heads/main'),
    (200, release('latest'), 'v2.7.6', 'refs/heads/main'),
    (200, release('v2.7.7', draft=True), 'v2.7.6', 'refs/heads/main'),
    (200, release('v2.7.7', prerelease=True), 'v2.7.6', 'refs/heads/main'),
    (200, release('v2.7.6'), None, 'refs/heads/main'),
    (200, release('v2.7.6'), '', 'refs/heads/main'),
    (200, release('v2.7.6'), 'v2.7', 'refs/heads/main'),
    (200, release('v2.7.6'), 'v2.7.6', 'refs/heads/other'),
])
def test_unavailable_or_malformed_lookup_never_authorizes_publication(tmp_path, status, body, tag, ref):
    result, output, summary, _ = gate(tmp_path, status=status, body=body, tag=tag, ref=ref)
    assert result.returncode != 0
    assert not output.exists()


def test_every_publication_step_requires_the_release_to_be_current():
    job = documentation_job()
    assert '    concurrency:\n      group: github-pages\n' in job
    steps = re.split(r'^      - ', job.split('    steps:\n', 1)[1], flags=re.M)[1:]
    freshness = next(i for i, step in enumerate(steps) if 'id: freshness' in step)
    for step in steps[freshness + 1:]:
        assert "if: steps.freshness.outputs.current == 'true'" in step


def test_gate_is_given_the_release_tag_the_manual_was_built_from():
    jobs = yaml.safe_load(WORKFLOW.read_text())['jobs']
    assert jobs['documentation']['env']['RELEASE_TAG'] == '${{ needs.stable-manual.outputs.release-tag }}'
    assert jobs['stable-manual']['outputs']['release-tag'] == '${{ needs.release.outputs.git-tag }}'
    assert jobs['stable-manual']['env']['RELEASE_TAG'] == '${{ needs.release.outputs.git-tag }}'
