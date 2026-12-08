# SPDX-License-Identifier: Apache-2.0
"""Save the packaging image, or reuse verified bytes in the standard devcontainer."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def configuration(image, destination, expected_id=None):
    if expected_id is not None:
        if (not re.fullmatch(r'sha256:[0-9a-f]{64}', expected_id)
                or not re.fullmatch(r'ghcr.io/living-proof-labs/livingproof:[0-9]+\.[0-9]+\.[0-9]+-development-(amd64|arm64)', image)):
            raise ValueError('Expected a verified archive development tag and full image ID')
        actual = subprocess.check_output(
            ['docker', 'image', 'inspect', '--format', '{{.Id}}', image], text=True).strip()
        if actual != expected_id:
            raise ValueError('Development tag does not resolve to verified archive image ID')
    elif not re.fullmatch(r'ghcr.io/living-proof-labs/livingproof@sha256:[0-9a-f]{64}', image):
        raise ValueError('Use an immutable released manifest digest')
    config = json.loads((ROOT / '.devcontainer/devcontainer.json').read_text())
    config.pop('build', None)
    config['image'] = image
    Path(destination).write_text(json.dumps(config, indent=2) + '\n')


def main():
    command, value, *rest = sys.argv[1:]
    if command == 'config':
        configuration(value, rest[0])
        return
    if value not in ('amd64', 'arm64'):
        raise ValueError('Unsupported architecture')
    archive = ROOT / f'dist/development-image-{value}.tar'
    if command == 'save':
        archive.parent.mkdir(exist_ok=True)
        image = os.environ['LIVINGPROOF_DEVELOPMENT_IMAGE']
        subprocess.run(['docker', 'save', '-o', str(archive), image], check=True)
        image_id = subprocess.check_output(
            ['docker', 'image', 'inspect', '--format', '{{.Id}}', image], text=True).strip()
        if os.environ.get('GITHUB_ENV'):
            with open(os.environ['GITHUB_ENV'], 'a') as stream:
                stream.write(f'LIVINGPROOF_DEVELOPMENT_IMAGE={image_id}\n')
    elif command in ('load', 'reuse'):
        directory = ROOT / (rest[0] if command == 'reuse' else 'dist')
        archive = directory / archive.name
        entries = (directory / f'SHA256SUMS-{value}').read_text().splitlines()
        expected, = [line.split()[0] for line in entries if line.split()[-1] == archive.name]
        with archive.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
                raise ValueError('Development image archive checksum mismatch')
        subprocess.run(['docker', 'load', '-i', str(archive)], check=True)
        # The archive config identifies the exact content, independently of mutable tags.
        import tarfile
        with tarfile.open(archive) as stream:
            entry, = json.load(stream.extractfile('manifest.json'))
            image = 'sha256:' + hashlib.sha256(stream.extractfile(entry['Config']).read()).hexdigest()
        if command == 'reuse':
            subprocess.run(['docker', 'tag', image, os.environ['LIVINGPROOF_DEVELOPMENT_IMAGE']], check=True)
        else:
            tag, = [tag for tag in entry.get('RepoTags', [])
                    if re.fullmatch(r'ghcr.io/living-proof-labs/livingproof:[0-9]+\.[0-9]+\.[0-9]+-development-' + value, tag)]
            configuration(tag, rest[0], expected_id=image)
    else:
        raise ValueError('Unknown operation')


if __name__ == '__main__':
    main()
