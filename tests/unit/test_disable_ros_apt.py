# SPDX-License-Identifier: Apache-2.0
"""The development image leaves no packages.ros.org source for a plain `apt-get update` (#199).

docker/disable-ros-apt.sh runs against a copy of the base image's apt layout: the ROS
source is a symlink into the ros2-apt-source package's directory, next to ubuntu.sources.
"""
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'docker/disable-ros-apt.sh'
UBUNTU = 'Types: deb\nURIs: http://archive.ubuntu.com/ubuntu/\nSuites: noble\nComponents: main\n'
ROS = ('Types: deb deb-src\nURIs: http://packages.ros.org/ros2/ubuntu\nSuites: noble\n'
       'Components: main\nSigned-By:  -----BEGIN PGP PUBLIC KEY BLOCK-----\n .\n AAAA\n'
       ' -----END PGP PUBLIC KEY BLOCK-----\n')


def _layout(tmp_path):
    package = tmp_path / 'usr/share/ros-apt-source'
    sources = tmp_path / 'etc/apt/sources.list.d'
    package.mkdir(parents=True)
    sources.mkdir(parents=True)
    (package / 'ros2.sources').write_text(ROS)
    (sources / 'ros2.sources').symlink_to(package / 'ros2.sources')
    (sources / 'ubuntu.sources').write_text(UBUNTU)
    return sources


def _run(sources):
    return subprocess.run(['sh', str(SCRIPT)], env={**os.environ, 'LPL_APT_SOURCES_DIR': str(sources)},
                          capture_output=True, text=True, check=True)


def _hosts(sources):
    """The hosts a plain `apt-get update` would fetch from, as apt itself lists them."""
    result = subprocess.run(
        ['apt-get', '-o', f'Dir::Etc::sourcelist={sources}/none',
         '-o', f'Dir::Etc::sourceparts={sources}', '-o', f'Dir::State::lists={sources}/lists',
         '-o', 'Debug::NoLocking=1', 'update', '--print-uris'],
        capture_output=True, text=True, check=True)
    return {line.split("'")[1].split('/')[2] for line in result.stdout.splitlines() if "'" in line}


def test_the_ros_source_is_disabled_and_the_ubuntu_source_is_kept(tmp_path):
    sources = _layout(tmp_path)
    _run(sources)
    ros = sources / 'ros2.sources'
    assert ros.is_symlink()  # Edited in place; the package's link is not replaced.
    assert ros.read_text().startswith('Enabled: no\nTypes: deb deb-src\n')
    assert 'packages.ros.org' in ros.read_text()  # Still configured, for opting in.
    assert (sources / 'ubuntu.sources').read_text() == UBUNTU


def test_running_it_twice_changes_nothing_more(tmp_path):
    sources = _layout(tmp_path)
    _run(sources)
    first = (sources / 'ros2.sources').read_text()
    assert _run(sources).stdout == ''
    assert (sources / 'ros2.sources').read_text() == first


def test_an_image_without_a_ros_source_is_left_alone(tmp_path):
    sources = _layout(tmp_path)
    (sources / 'ros2.sources').unlink()
    _run(sources)
    assert [path.name for path in sources.iterdir()] == ['ubuntu.sources']
    assert (sources / 'ubuntu.sources').read_text() == UBUNTU


@pytest.mark.skipif(shutil.which('apt-get') is None, reason='needs apt')
def test_apt_no_longer_reads_ros_but_can_be_switched_back_on(tmp_path):
    sources = _layout(tmp_path)
    assert _hosts(sources) == {'archive.ubuntu.com', 'packages.ros.org'}
    _run(sources)
    assert _hosts(sources) == {'archive.ubuntu.com'}
    # The documented opt-in: delete the `Enabled: no` line.
    ros = sources / 'ros2.sources'
    ros.write_text(ros.read_text().replace('Enabled: no\n', '', 1))
    assert _hosts(sources) == {'archive.ubuntu.com', 'packages.ros.org'}
