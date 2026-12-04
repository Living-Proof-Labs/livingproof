# SPDX-License-Identifier: Apache-2.0
"""Behaviour of the built development image (#193, #191, #192).

Runs against LIVINGPROOF_DEVELOPMENT_IMAGE after `task dev:layer`, offline and as the
image's default user, the way repositories use it.
"""
import json
import os
from pathlib import Path
import re
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
IMAGE = os.environ.get('LIVINGPROOF_DEVELOPMENT_IMAGE', 'livingproof-development:local')
VERSION = re.compile(r'\d+\.\d+')


def run(script, stdin=None):
    """Run a bash script in a fresh offline container; stdin feeds a `python -` probe."""
    result = subprocess.run(
        ['docker', 'run', '--rm', '-i', '--pull', 'never', '--network', 'none',
         IMAGE, 'bash', '-c', script],
        input=stdin or '', capture_output=True, text=True, timeout=300,
    )
    print(result.stdout)
    print(result.stderr)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.mark.parametrize('command', [
    'uv --version', 'uvx --version', 'task --version', 'node --version', 'npm --version',
    'npx --version', 'mcap --version', 'jq --version',
])
def test_each_tool_runs_and_reports_a_version(command):
    assert VERSION.search(run(command))


def test_npm_runs_package_scripts_with_the_bundled_node():
    output = run(
        'cd "$(mktemp -d)" && '
        """printf '{"name":"probe","version":"1.0.0","scripts":{"probe":"node -p process.version"}}' """
        '> package.json && npm run --silent --offline probe && node --version')
    via_npm, direct = output.splitlines()
    assert via_npm == direct


def test_jq_filters_json():
    assert run("""printf '{"tools":["jq"]}' | jq -r '.tools[0]'""") == 'jq'


def test_ros2_jazzy_creates_a_node():
    output = run(
        '. /opt/ros/jazzy/setup.bash && echo "$ROS_DISTRO" && ros2 pkg prefix rclpy && '
        '/usr/bin/python3 -c "import rclpy; rclpy.init(); node = rclpy.create_node(\'probe\'); '
        'print(node.get_name()); node.destroy_node(); rclpy.shutdown()"')
    assert output.splitlines() == ['jazzy', '/opt/ros/jazzy', 'probe']


def _update_hosts(prefix=''):
    """The hosts a plain `apt-get update` would fetch from, listed by apt itself (offline)."""
    output = run(
        f'{prefix}apt-get -o Dir::Etc::sourceparts="${{sources:-/etc/apt/sources.list.d}}" '
        '-o Dir::State::lists="$(mktemp -d)" -o Debug::NoLocking=1 update --print-uris')
    return {line.split("'")[1].split('/')[2] for line in output.splitlines() if "'" in line}


def test_a_plain_apt_update_does_not_fetch_from_packages_ros_org():
    """#199: consumers run `apt-get update` with errors on; ROS's mirror must not be in it."""
    hosts = _update_hosts()
    # amd64 reads archive.ubuntu.com and arm64 ports.ubuntu.com.
    assert any(host.endswith('.ubuntu.com') for host in hosts), hosts
    assert 'packages.ros.org' not in hosts, hosts


def test_the_ros_source_stays_configured_and_can_be_switched_back_on():
    """Deleting the `Enabled: no` line is the documented opt-in for ros-jazzy-* packages."""
    hosts = _update_hosts(
        'sources="$(mktemp -d)" && cp -L /etc/apt/sources.list.d/*.sources "$sources" && '
        "sed -i '/^Enabled: no$/d' \"$sources\"/*.sources && ")
    assert 'packages.ros.org' in hosts, hosts


def test_egl_renders_a_mujoco_scene_offscreen_without_a_gpu():
    """The sim job: MuJoCo from the Living Proof virtualenv renders through EGL."""
    script = (
        'import mujoco, numpy\n'
        'model = mujoco.MjModel.from_xml_string(\n'
        '    \'<mujoco><worldbody><light pos="0 0 3"/>\'\n'
        '    \'<geom type="sphere" size=".2" rgba="1 0 0 1"/></worldbody></mujoco>\')\n'
        'data = mujoco.MjData(model)\n'
        'mujoco.mj_forward(model, data)\n'
        'with mujoco.Renderer(model, 48, 64) as renderer:\n'
        '    renderer.update_scene(data)\n'
        '    image = renderer.render()\n'
        'print(image.shape, int(image[..., 0].max()))\n'
    )
    output = run('MUJOCO_GL=egl PYOPENGL_PLATFORM=egl /opt/livingproof/bin/python -', script)
    shape, red = output.rsplit(' ', 1)
    assert shape == '(48, 64, 3)'
    assert int(red) > 0


def test_chromium_runtime_libraries_load():
    libraries = [
        'libnss3.so', 'libnspr4.so', 'libatk-1.0.so.0', 'libatk-bridge-2.0.so.0',
        'libatspi.so.0', 'libcups.so.2', 'libdbus-1.so.3', 'libdrm.so.2', 'libgbm.so.1',
        'libglib-2.0.so.0', 'libxkbcommon.so.0', 'libX11.so.6', 'libxcb.so.1',
        'libXcomposite.so.1', 'libXdamage.so.1', 'libXext.so.6', 'libXfixes.so.3',
        'libXrandr.so.2', 'libasound.so.2', 'libpango-1.0.so.0', 'libcairo.so.2',
        'libEGL.so.1',
    ]
    run('/usr/bin/python3 -c "import ctypes, sys; [ctypes.CDLL(name) for name in sys.argv[1:]]" '
        + ' '.join(libraries))


def test_living_proof_libraries_are_installed_in_their_virtualenv():
    """The image's virtualenv holds the staged wheel set the image was built from."""
    requirements = (ROOT / 'dist/wheels/image-requirements.txt').read_text().split()
    expected = dict(line.split('==', 1) for line in requirements)
    probe = (
        'import importlib.metadata as m, json, sys\n'
        f'names = {sorted(expected) + ["livingproof", "livingproof-common"]!r}\n'
        'print(json.dumps({"prefix": sys.prefix, "base": sys.base_prefix,'
        ' "python": list(sys.version_info[:2]),'
        ' "versions": {name: m.version(name) for name in names}}))\n'
    )
    result = json.loads(run('/opt/livingproof/bin/python -', probe))
    assert result['prefix'] == '/opt/livingproof'
    assert result['base'] == '/usr'
    assert result['python'] == [3, 12]
    assert {name: result['versions'][name] for name in expected} == expected
    root_wheel, = (ROOT / 'dist/wheels').glob('livingproof-*.whl')
    assert result['versions']['livingproof'] == root_wheel.name.split('-')[1]
    run('livingproof --help && test "$(command -v livingproof)" = /opt/livingproof/bin/livingproof')
    # The image's own Python does not see them: they stay inside the virtualenv.
    run('! /usr/bin/python3 -c "import livingproof" 2>/dev/null')


def _layers(image):
    output = subprocess.check_output(
        ['docker', 'image', 'inspect', '--format', '{{json .RootFS.Layers}}', image], text=True)
    return json.loads(output)


def test_library_bump_rebuilds_only_the_library_layer(tmp_path):
    """Change the staged wheel set and rebuild: every tool step must come from the cache."""
    wheels = ROOT / 'dist/wheels'
    root_wheel, = wheels.glob('livingproof-*.whl')
    version = root_wheel.name.split('-')[1]
    probe = wheels / 'library-bump-probe.txt'
    tag = 'livingproof-development:library-bump-probe'
    probe.write_text('changes the Living Proof library input only\n')
    try:
        result = subprocess.run(
            ['docker', 'compose', '--progress', 'plain', 'build', 'development'],
            cwd=ROOT, capture_output=True, text=True, timeout=1800,
            env={**os.environ, 'LIVINGPROOF_DEVELOPMENT_IMAGE': tag, 'VERSION': version},
        )
    finally:
        probe.unlink()
    log = result.stdout + result.stderr
    artifacts = ROOT / 'artifacts'
    artifacts.mkdir(exist_ok=True)
    (artifacts / 'development-library-bump-build.log').write_text(log)
    print(log)
    assert result.returncode == 0
    steps, cached = {}, set()
    for line in log.splitlines():
        if match := re.match(r'#(\d+) \[development\s+(\d+)/\d+\] (.*)$', line):
            steps[int(match[2])] = (match[1], match[3])
        elif match := re.match(r'#(\d+) CACHED$', line):
            cached.add(match[1])
    library = [index for index, (_, text) in steps.items() if 'dist/wheels' in text]
    assert len(library) == 1, steps
    for index, (vertex, text) in sorted(steps.items()):
        if text.startswith('FROM '):
            continue
        if index < library[0]:
            assert vertex in cached, f'tool step {index} rebuilt: {text}'
        else:
            assert vertex not in cached, f'library step {index} was not rebuilt: {text}'
    try:
        assert _layers(tag)[:-1] == _layers(IMAGE)[:-1]
    finally:
        subprocess.run(['docker', 'image', 'rm', tag], check=False, capture_output=True)
