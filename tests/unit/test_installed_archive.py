# SPDX-License-Identifier: Apache-2.0
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DIGEST = 'sha256:' + 'a' * 64
IMAGE = f'ghcr.io/living-proof-labs/livingproof:2.4.3-development@{DIGEST}'


@pytest.fixture(scope='module')
def archive():
    spec = importlib.util.spec_from_file_location('installed_archive', ROOT / 'tools/installed_archive.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_pinned_development_image_is_what_the_receiver_runs(archive):
    config = (ROOT / '.devcontainer/devcontainer.json').read_text()
    assert archive.released_image(config) == json.loads(config)['image']


def test_a_released_digest_pinned_development_image_is_accepted(archive):
    assert archive.released_image(json.dumps({'image': IMAGE})) == IMAGE


@pytest.mark.parametrize('image', [
    'ghcr.io/living-proof-labs/livingproof:2.4.3-development',
    'ghcr.io/living-proof-labs/livingproof:latest-development@' + DIGEST,
    'ghcr.io/living-proof-labs/livingproof:2.4.3@' + DIGEST,
    'ghcr.io/living-proof-labs/livingproof@' + DIGEST,
    'ghcr.io/other/livingproof:2.4.3-development@' + DIGEST,
    f'ghcr.io/living-proof-labs/livingproof:2.4.3-development@{DIGEST}\nextra',
    None,
])
def test_a_mutable_or_foreign_image_is_refused(archive, image):
    with pytest.raises(ValueError, match='digest-pinned released'):
        archive.released_image(json.dumps({'image': image}))


def test_a_build_selector_is_not_a_released_image(archive):
    build = {'build': {'dockerfile': '../Dockerfile', 'target': 'development'}}
    with pytest.raises(ValueError, match='digest-pinned released'):
        archive.released_image(json.dumps(build))


def test_the_archive_installed_in_the_fresh_environment_is_accepted(archive, tmp_path):
    module = tmp_path / 'env/lib/python3.12/site-packages/livingproof/__init__.py'
    module.parent.mkdir(parents=True)
    module.touch()
    assert archive.require_inside(str(module), str(tmp_path / 'env')) == module.resolve()


def test_a_copy_bundled_in_the_image_cannot_stand_in_for_the_archive(archive, tmp_path):
    bundled = tmp_path / 'opt/livingproof/lib/python3.12/site-packages/livingproof/__init__.py'
    bundled.parent.mkdir(parents=True)
    bundled.touch()
    with pytest.raises(SystemExit, match='is not inside the environment'):
        archive.require_inside(str(bundled), str(tmp_path / 'fresh'))


def test_the_source_checkout_cannot_stand_in_for_the_archive(archive, tmp_path):
    with pytest.raises(SystemExit, match='is not inside the environment'):
        archive.require_inside(str(ROOT / 'src/livingproof/__init__.py'), str(tmp_path / 'fresh'))


def test_a_link_out_of_the_environment_does_not_count_as_inside(archive, tmp_path):
    outside = tmp_path / 'bundled/livingproof'
    outside.mkdir(parents=True)
    (outside / '__init__.py').touch()
    site = tmp_path / 'env/lib/python3.12/site-packages'
    site.mkdir(parents=True)
    (site / 'livingproof').symlink_to(outside)
    with pytest.raises(SystemExit, match='is not inside the environment'):
        archive.require_inside(str(site / 'livingproof/__init__.py'), str(tmp_path / 'env'))
