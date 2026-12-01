# SPDX-License-Identifier: Apache-2.0
"""Run the Dockerfile's actual fetch function against redirected HTTP responses."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import threading

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('statuses,expected', [([618, 200], 0), ([618]*3, 22), ([403], 22)])
@pytest.mark.parametrize('asset', ['task_linux_amd64.tar.gz', 'task_linux_arm64.tar.gz', 'task_checksums.txt'])
def test_original_url_retry(tmp_path, statuses, expected, asset):
    paths = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            paths.append(self.path)
            if self.path == '/release':
                attempt = paths.count('/release')
                self.send_response(302)
                self.send_header('Location', f'/signed/{attempt}?secret=hidden')
                self.end_headers()
            else:
                self.send_response(statuses[paths.count('/release')-1])
                self.end_headers()
                self.wfile.write(b'verified bytes')

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    dockerfile = (ROOT / 'Dockerfile').read_text()
    function = dockerfile.split('    fetch_task() {', 1)[1].split('    arch=', 1)[0]
    function = ('fetch_task() {' + function).replace('\\\n', '\n')
    try:
        result = subprocess.run(
            ['sh', '-c', function + '\nfetch_task "$1" "$2"', 'test', asset,
             f'http://127.0.0.1:{server.server_port}/release'],
            cwd=tmp_path, capture_output=True, text=True, timeout=15,
        )
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
    assert result.returncode == expected
    assert paths.count('/release') == len(statuses)
    assert paths == [path for n in range(1, len(statuses)+1)
                     for path in ['/release', f'/signed/{n}?secret=hidden']]
    assert 'hidden' not in result.stderr and '/signed/' not in result.stderr
    assert f'Task asset {asset}:' in result.stderr
    assert not (tmp_path / (asset + '.part')).exists()
    if expected:
        assert not (tmp_path / asset).exists()
    else:
        assert (tmp_path / asset).read_bytes() == b'verified bytes'
        # HTTP success cannot bypass the existing independent checksum gate.
        (tmp_path / 'task_checksums.txt').write_text(
            hashlib.sha256(b'correct archive').hexdigest() + '  archive\n')
        (tmp_path / 'archive').write_bytes(b'verified bytes')
        check = subprocess.run(['sha256sum', '--ignore-missing', '-c', 'task_checksums.txt'],
                               cwd=tmp_path, capture_output=True)
        assert check.returncode != 0
    assert 'sha256sum --ignore-missing -c task_checksums.txt;' in dockerfile
