# SPDX-License-Identifier: Apache-2.0
"""Temporary hosted comparison; emit only allowlisted headers and checksums."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib
import urllib.error
import urllib.request

root = Path(sys.argv[1]).resolve() if len(sys.argv) == 2 else Path(__file__).resolve().parents[1]
print(json.dumps({'checkout': subprocess.check_output(
    ['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip(),
    'lock_sha256': hashlib.sha256((root / 'uv.lock').read_bytes()).hexdigest()}), flush=True)
project = tomllib.loads((root / 'pyproject.toml').read_text())
url = project['tool']['uv']['sources']['livingproof-common']['url']
lock = tomllib.loads((root / 'uv.lock').read_text())
package = next(p for p in lock['package'] if p['name'] == 'livingproof-common')
expected = package['wheels'][0]['hash'].removeprefix('sha256:')
headers = ('content-type', 'content-length', 'content-range', 'accept-ranges',
           'age', 'x-cache', 'x-cache-hits', 'via')
failed_integrity = False
for mode in ('full', 'range'):
    request = urllib.request.Request(url, headers={'Range': 'bytes=0-31'} if mode == 'range' else {})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = response.read(32 if mode == 'range' else 16 * 1024 * 1024)
            result = {'mode': mode, 'status': response.status,
                      'headers': {k: response.headers[k] for k in headers if k in response.headers},
                      'bytes_read': len(body), 'body_sha256': hashlib.sha256(body).hexdigest()}
            if mode == 'full':
                result['matches_lock'] = result['body_sha256'] == expected
                failed_integrity |= not result['matches_lock']
            print(json.dumps(result), flush=True)
    except urllib.error.HTTPError as error:
        print(json.dumps({'mode': mode, 'status': error.code,
                          'headers': {k: error.headers[k] for k in headers if k in error.headers}}), flush=True)
    except Exception as error:
        # Exception strings can contain signed redirect URLs; never print them.
        print(json.dumps({'mode': mode, 'error_type': type(error).__name__}), flush=True)

with tempfile.TemporaryDirectory(prefix='common-transport-') as directory:
    env = {**os.environ, 'UV_CACHE_DIR': directory + '/cache',
           'UV_PROJECT_ENVIRONMENT': directory + '/venv'}
    result = subprocess.run(['task', 'setup'], cwd=root, env=env, capture_output=True, text=True)
    output = re.sub(r'https?://[^\s\x1b]+', '[URL redacted]', result.stdout + result.stderr)
    print(output, flush=True)
    print(json.dumps({'entrypoint': 'task setup', 'clean_cache': True,
                      'exit_code': result.returncode}), flush=True)
    if result.returncode == 0:
        offline = subprocess.run(['uv', 'sync', '--locked', '--offline', '--inexact',
                                  '--no-python-downloads'], cwd=root,
                                 env={**env, 'UV_PROJECT_ENVIRONMENT': directory + '/offline-venv'},
                                 capture_output=True, text=True)
        print(re.sub(r'https?://[^\s\x1b]+', '[URL redacted]',
                     offline.stdout + offline.stderr), flush=True)
        print(json.dumps({'entrypoint': 'uv sync --locked --offline', 'fresh_venv': True,
                          'exit_code': offline.returncode}), flush=True)
        if offline.returncode:
            raise SystemExit(offline.returncode)
    if failed_integrity:
        raise SystemExit('Full GET failed the canonical lock checksum')
    raise SystemExit(result.returncode)
