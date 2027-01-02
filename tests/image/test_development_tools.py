# SPDX-License-Identifier: Apache-2.0
"""Behaviour of the built development image (#193, #191, #192).

Runs against LIVINGPROOF_DEVELOPMENT_IMAGE after `task dev:layer`, offline and as the
image's default user, the way repositories use it.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import time
import urllib.request

from packaging.requirements import Requirement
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
    'npx --version', 'mcap --version', 'jq --version', 'gh --version',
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


def test_the_trial_video_path_encodes_and_decodes_a_vp9_webm_offline():
    """sim-mujoco[media] records each trial as VP9 WebM through PyAV, on livingproof-sim 2
    and livingproof-robot 2."""
    script = (
        'import importlib.metadata as m, io, av, numpy\n'
        'import livingproof_sim_mujoco.screencast as screencast\n'
        'buffer = io.BytesIO()\n'
        'with av.open(buffer, "w", format="webm") as container:\n'
        '    stream = container.add_stream("libvpx-vp9", rate=25)\n'
        '    stream.width, stream.height, stream.pix_fmt = 64, 48, "yuv420p"\n'
        '    for i in range(5):\n'
        '        frame = av.VideoFrame.from_ndarray(\n'
        '            numpy.full((48, 64, 3), i * 40, numpy.uint8), format="rgb24")\n'
        '        container.mux(stream.encode(frame))\n'
        '    container.mux(stream.encode())\n'
        'buffer.seek(0)\n'
        'with av.open(buffer) as container:\n'
        '    codec = container.streams.video[0].codec_context.name\n'
        '    frames = sum(1 for _ in container.decode(video=0))\n'
        'print(m.version("livingproof-sim"), m.version("livingproof-robot"), codec, frames,'
        ' screencast.MEDIA_TYPE)\n'
    )
    sim, robot, codec, frames, media_type = run('/opt/livingproof/bin/python -', script).split()
    assert int(sim.split('.')[0]) >= 2
    assert int(robot.split('.')[0]) >= 2
    assert (codec, int(frames), media_type) == ('vp9', 5, 'video/webm')




def _probe(name, *args):
    script = (ROOT / 'tests/image' / name).read_text()
    command = ' '.join(['/opt/livingproof/bin/python', '-', *map(shlex.quote, args)])
    return json.loads(run(command, script).splitlines()[-1])


def test_the_verifier_checks_the_trial_command_against_livingproof_robot_2():
    """The image's verifier and its livingproof-robot 2 agree on the trial command.

    A velocity_command runs and writes a run. A command key that robot 2's command schema
    refuses is refused by the verifier before any trial, with nothing written, instead of
    becoming a run the image's robots would fail on.
    """
    walking = _probe('verifier_trial_probe.py', '{"velocity_command": [0.5, 0, 0]}', 'plain')
    assert (walking['code'], walking['written']) == (0, True), walking
    refused = _probe('verifier_trial_probe.py', '{"gait": "walk"}', 'plain')
    assert (refused['code'], refused['written']) == (1, False), refused
    assert 'livingproof-robot command schema' in refused['stderr'], refused
    assert "'gait' was unexpected" in refused['stderr'], refused


def test_the_images_verifier_runs_the_system_test_fixture_config():
    """The image's verifier accepts the fixture config the system test stages.

    The config is livingproof-verifier-config/2.0.0 with no trial.evidence_manifest; the verifier
    generates the manifest. A verifier before 18.0.0 refuses it (exit 1, nothing written), and
    18.0.0 refuses the 1.0.0 form of the same config the same way.
    """
    path = ROOT / '.github/actions/system-test/config.json'
    found = _probe('system_test_config_probe.py', base64.b64encode(path.read_bytes()).decode())
    assert (found['code'], found['written']) == (0, True), found
    assert (found['verdict'], found['trial']) == ('PASS', 'livingproof-integration-fixture'), found
    old = json.loads(path.read_text())
    old['format'] = 'livingproof-verifier-config/1.0.0'
    old['trial']['evidence_manifest'] = 'manifest.json'
    refused = _probe('system_test_config_probe.py',
                     base64.b64encode(json.dumps(old).encode()).decode())
    assert (refused['code'], refused['written']) == (1, False), refused


def test_the_verifier_records_the_image_it_ran_in_as_run_provenance():
    """The image's verifier writes run.json provenance.image from the image's own
    LIVINGPROOF_IMAGE_VERSION and the digest-pinned LIVINGPROOF_IMAGE_REF its starter passes.

    livingproof-verifier before 16.2.0 records no provenance.image.
    """
    digest = 'sha256:' + 'ab' * 32
    ref = f'ghcr.io/living-proof-labs/livingproof:1.2.3@{digest}'
    version = run('printenv LIVINGPROOF_IMAGE_VERSION')
    trial = _probe('verifier_trial_probe.py', '{"velocity_command": [0.5, 0, 0]}', 'plain', ref)
    assert (trial['code'], trial['written']) == (0, True), trial
    assert trial['image'] == {'version': version, 'ref': ref, 'digest': digest}, trial
    unpinned = _probe('verifier_trial_probe.py', '{"velocity_command": [0.5, 0, 0]}', 'plain')
    assert unpinned['image'] == {'version': version}, unpinned


def test_run_integrity_accepts_the_trial_the_verifier_names():
    """The image's Run Integrity reads the one named trial its verifier records.

    A simulator trial run through the verifier completes Run Integrity with no findings. A
    verifier that records trial counts instead gives missing-trial-name and an ERROR run.
    """
    trial = _probe('verifier_trial_probe.py', '{"velocity_command": [0.5, 0, 0]}', 'run-integrity')
    assert (trial['code'], trial['written']) == (0, True), trial
    assert trial['integrity'] == {'run': 'COMPLETED', 'findings': []}, trial


def test_the_reporter_assembles_the_run_the_verifier_wrote_and_refuses_artifact_role_trial():
    """The image's reporter assembles a run the image's verifier wrote, provenance.image included.

    A run folder whose artifact has role trial, which livingproof-results 3 no longer accepts,
    is refused by the reporter with nothing written (exit code 1).
    """
    result = _probe('reporter_assemble_probe.py')
    assert (result['verifier'], result['assemble'], result['assembled']) == (0, 0, True), result
    image, = result['image']
    assert set(image) == {'version', 'ref', 'digest'}, result
    assert (result['assemble_trial_role'], result['assembled_trial_role']) == (1, False), result


def test_the_reporter_will_not_install_beside_a_results_that_refuses_the_images_runs():
    """The image's reporter requires a livingproof-results that accepts the verifier's runs.

    livingproof-results 3.0.0 refuses run.json provenance.image, which the image's verifier
    writes. 2.7.4 accepts artifact role trial, which the reporter refuses. The reporter's
    requirement must admit neither, and must admit the results the image ships.
    """
    result = _probe('reporter_assemble_probe.py')
    requirement, = [Requirement(line) for line in result['reporter_requires']
                    if Requirement(line).name == 'livingproof-results']
    assert not requirement.specifier.contains('2.7.4'), result
    assert not requirement.specifier.contains('3.0.0'), result
    assert requirement.specifier.contains(result['results']), result


def test_the_reporter_preserves_more_available_without_unlisted_runs():
    """Capped results with more_available: true assemble cleanly without an unlisted older run."""
    result = _probe('reporter_assemble_probe.py')
    assert (result['capped_index'], result['capped_assemble'], result['capped_assembled']) == (
        0, 0, True), result
    summary = result['capped_summary']
    assert summary['limit'] == 1, result
    assert summary['count'] == 1, result
    assert len(summary['listed']) == 1, result
    assert summary['stored'] == summary['listed'], result
    assert summary['more_available'] is True, result
    assert summary['problems'] == [], result


def test_the_g1_robot_uses_the_images_livingproof_robot_schemas():
    """The image's G1 robot reports actuator_targets and refuses unknown inputs, and the
    image's livingproof-robot refuses an int too large for a float, a non-finite Decimal
    (livingproof-robot 2.1 accepts Decimal NaN, sNaN and Infinity), a complex value and a
    finite Decimal too big for a float (livingproof-robot 3 accepts complex('nan') and
    Decimal('1E+400')) with the failing key, and the image's livingproof-sim refuses a target
    for an actuator the G1 model lacks and a complex or NaN Decimal target for one it has
    with ContractValidationError naming that actuator (livingproof-sim 3 raises a raw
    TypeError or InvalidOperation)."""
    found = _probe('g1_robot_probe.py')
    key = "command['velocity_command'][0]"
    refused = ['ContractValidationError', found.get('sim_actuator')]
    assert found.get('sim_actuator'), found
    assert found == {
        'observe': ['actuator_targets', 'tick'],
        'apply': 'refused',
        'huge': key,
        'decimal': {'NaN': key, 'sNaN': key, 'Infinity': key},
        'unfloatable': {"complex('nan')": key, "Decimal('1E+400')": key},
        'sim_targets': ['no-such-joint', True],
        'sim_actuator': found['sim_actuator'],
        'sim_unfloatable': {
            "complex('nan')": refused, "Decimal('NaN')": refused, "Decimal('sNaN')": refused,
        },
    }, found


def _hallway():
    return base64.b64encode((ROOT / 'tests/image/fixtures/hallway-open.json').read_bytes()).decode()


def _hallway_0_9_0():
    return base64.b64encode(
        (ROOT / 'tests/image/fixtures/hallway-open-0.9.0.json').read_bytes()
    ).decode()


def test_the_g1_robot_walks_the_hallway_scenario_and_the_scenario_evaluator_grades_it():
    """G1 walks the walk-hallway scenario in the image's MuJoCo simulator, and the image's
    scenario evaluator grades the trial the verifier recorded.

    The trial is cut to one second, so the exit is not reached: G1 must walk forward and stay
    up, and the lateral, wall and fall steps are graded from the recorded limits. The scenario is
    walk-hallway 0.3.0 (livingproof-scenario-parameters 6) on the supported finish-line
    hallway-open 0.9.0 world (world contract 0.6.0); the evaluator grades it through the catalog
    roots the trial names, which evaluator-scenario 1 ignored for walk-hallway (INCONCLUSIVE,
    whatever G1 did). G1 4.x stops the run (its observation has targets, which livingproof-robot
    2 refuses).
    """
    found = _probe('g1_scenario_probe.py', _hallway_0_9_0())
    assert (found['code'], found.get('outcome'), found.get('end')) == (0, 'PASS', 'time_limit'), found
    # The config sets no trial.name, so the verifier names the trial after its scenario, robot
    # and sim (livingproof-verifier 20.11.0), with an x hash for the trial's duration and profile files.
    assert re.fullmatch(r'walk-hallway-g1-mujoco-x[0-9a-f]{8}', found['trial']), found
    assert found['forward_m'] > 0.2 and found['base_height_m'] > 0.5, found
    assert found['steps'] == {
        'hallway-exit-reached': 'INCONCLUSIVE',
        'hallway-lateral-limit': 'PASS',
        'hallway-wall-contact': 'PASS',
        'hallway-fall': 'PASS',
    }, found


def test_the_g1_hallway_trial_starts_at_the_scenarios_start_place():
    """The image's verifier passes the scenario's start place to the simulator setup, and the
    image's MuJoCo simulator puts G1 there.

    walk-hallway 0.3.0 starts at the world's spawn-entrance pose. livingproof-verifier before 20
    sends no start, so the base begins at the world origin instead.
    """
    world = json.loads((ROOT / 'tests/image/fixtures/hallway-open-0.9.0.json').read_text())
    spawn, = [place['position'] for place in world['places'] if place['name'] == 'spawn-entrance']
    found = _probe('g1_scenario_probe.py', _hallway_0_9_0())
    assert found['code'] == 0, found
    x, y = found['start_xy']
    assert abs(x - spawn[0]) < 0.1 and abs(y - spawn[1]) < 0.1, found

def test_the_g1_run_names_its_scenario_and_world_and_lists_their_copies():
    """The image's verifier, on a real G1 MuJoCo walk-hallway run, copies the scenario spec and
    the world document into the run and names both in run.json (verifier#89).

    run.json has top-level scenario and world, each {id, version, sha256}. Each sha256 is the
    sha256 of the catalog file the run used (the installed walk-hallway parameters, the
    hallway-open 0.9.0 world bytes) and equals its artifact entry's sha256 (roles x-scenario-spec
    and x-world). A verifier before 18.0.0 writes neither, and livingproof-results before 3.2.0
    refuses them.
    """
    found = _probe('g1_scenario_probe.py', _hallway_0_9_0())
    assert found['code'] == 0, found
    assert found['copies'] == found['catalog'], found
    assert found['named'] == {
        'scenario': {'id': 'walk-hallway', 'version': '0.3.0',
                     'sha256': found['catalog']['x-scenario-spec']},
        'world': {'id': 'hallway-open', 'version': '0.9.0',
                  'sha256': found['catalog']['x-world']},
    }, found


def test_the_image_reads_released_worlds_offline_from_livingproof_worlds():
    """The image ships livingproof-worlds (worlds#89): a world resolves by id and version with
    no network and no catalog checkout, and its bytes are the catalog's.

    hallway-open 0.2.0 is released in the package. Its sha256 equals the fixture's, which is
    the catalog file byte for byte. A repository that names a world by id@version, such as the
    customer template, then needs no world document of its own.
    """
    found = json.loads(run(
        "/opt/livingproof/bin/python -c '"
        "import json, livingproof_worlds as w; "
        "print(json.dumps({\"sha256\": w.world_sha256(\"hallway-open\", \"0.2.0\"), "
        "\"available\": w.available_worlds()}))'"))
    fixture = hashlib.sha256((ROOT / 'tests/image/fixtures/hallway-open.json').read_bytes())
    assert found['sha256'] == fixture.hexdigest(), found
    assert ['hallway-open', '0.2.0'] in found['available'], found


def test_the_image_ships_the_round_trip_scenarios_in_livingproof_scenario_parameters():
    """Resolve all four specs in the installed image without a specs root (#455).

    The G1 package does not declare these scenarios. Verifier's pre-trial check must
    still resolve and retain the exact scenario and world, but must not run or grade them.
    """
    expected = {
        'walk-hallway-turn-return@0.2.0': ('hallway-open', '0.9.0'),
        'walk-hallway-backward-return@0.2.0': ('hallway-open', '0.9.0'),
        'walk-corner-turn-return@0.1.0': ('hallway-corner', '0.3.0'),
        'walk-corner-backward-return@0.1.0': ('hallway-corner', '0.3.0'),
    }
    found = _probe('round_trip_scenario_probe.py')
    assert set(found) == set(expected), found
    for ref, (world_id, world_version) in expected.items():
        scenario_id, scenario_version = ref.split('@', 1)
        entry = found[ref]
        assert entry.get('run_count') == 1, (ref, entry)
        assert (entry['code'], entry['verdict']) == (0, 'UNSUPPORTED'), (ref, entry)
        assert entry['evaluators'] == [], (ref, entry)
        assert entry['preconditions'] == [{
            'name': 'scenario_supported',
            'met': False,
            'detail': f'{scenario_id} is not named by the robot manifest scenarios',
        }], (ref, entry)
        assert entry['manifest_preconditions'] == entry['preconditions'], (ref, entry)
        assert entry['manifest_has_trial'] is False, (ref, entry)
        assert entry['manifest_trials'] == {'results': []}, (ref, entry)
        assert not ({'observation', 'video', 'stop-record', 'x-boundary-check'}
                    & set(entry['artifact_roles'])), (ref, entry)
        assert entry['copies'] == entry['catalog'], (ref, entry)
        assert entry['named'] == {
            'scenario': {
                'id': scenario_id,
                'version': scenario_version,
                'sha256': entry['catalog']['x-scenario-spec'],
            },
            'world': {
                'id': world_id,
                'version': world_version,
                'sha256': entry['catalog']['x-world'],
            },
        }, (ref, entry)
        assert {
            'round-trip-completed',
            'round-trip-route-limit',
            'round-trip-wall-contact',
            'round-trip-fall',
        } <= set(entry['expected_steps']), (ref, entry)


def test_a_trial_that_leaves_the_bounded_hallway_ends_there_and_is_graded_failed():
    """G1 told to walk sideways crosses the hallway's boundary. The image's verifier ends the
    trial there (end left-world) instead of running on to the time limit, and the scenario
    evaluator fails the lateral-limit step. livingproof-verifier 16 and livingproof-sim-mujoco 9.1
    have no boundary ending, so the trial runs to the time limit and nothing fails."""
    found = _probe('g1_scenario_probe.py', _hallway_0_9_0(),
                   '{"duration_s": 25, "command": {"velocity_command": [0.0, 0.5, 0.0]}}')
    assert (found['code'], found.get('outcome'), found.get('end')) == (0, 'PASS', 'left-world'), found
    assert found['verdict'] == 'FAIL', found
    assert found['steps']['hallway-lateral-limit'] == 'FAIL', found
    assert found['steps']['hallway-fall'] == 'PASS', found


def test_the_mujoco_simulator_checks_setup_trial_and_each_robots_own_model():
    """The image's MuJoCo simulator checks what it is given on entry. A valid setup runs; an
    unknown setup or trial key is refused with ContractValidationError whose key names it
    (sim-mujoco 6 ignores both). With no setup robot_model, a second run_with_robot checks that
    robot's own model and refuses one naming a base body its file lacks with ValueError before
    its control is called (sim-mujoco 8 ignores the model, reuses the first robot's and runs).
    When the robot's control raises livingproof-sim's EndTrial on its second call, run_with_robot
    makes no further call and returns the observations recorded up to it (livingproof-sim 4 has
    no EndTrial, and sim-mujoco 9.0 lets the exception propagate)."""
    found = _probe('sim_mujoco_probe.py', _hallway())
    assert found == {
        'valid': 3,
        'setup_unknown_key': ['ContractValidationError', 'colour'],
        'trial_unknown_key': ['ContractValidationError', 'colour'],
        'first_robot': 2,
        'first_robot_controlled': True,
        'second_robot_broken_model': ['ValueError', None],
        'second_robot_control_calls': 0,
        'ended_observations': 2,
        'ended_control_calls': 2,
    }, found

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
    # A line may carry extras (livingproof-sim-mujoco[media]==...); the distribution is the name.
    expected = {re.sub(r'\[.*\]', '', name): version
                for name, version in (line.split('==', 1) for line in requirements)}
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


def test_the_image_records_its_own_version_for_run_provenance():
    """LIVINGPROOF_IMAGE_VERSION is what the verifier writes as run.json provenance.image.version."""
    probe = (
        "import importlib.metadata as m, os\n"
        "print(os.environ['LIVINGPROOF_IMAGE_VERSION'], m.version('livingproof'))\n"
    )
    recorded, installed = run("/opt/livingproof/bin/python -", probe).split()
    assert recorded == installed
    # The reference is only known to whatever starts the container, so the image sets none.
    run('test -z "${LIVINGPROOF_IMAGE_REF:-}"')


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


REGISTRY_IMAGE = 'registry:2.8.3@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373'
MANIFESTS = ('application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json, '
             'application/vnd.docker.distribution.manifest.list.v2+json, '
             'application/vnd.docker.distribution.manifest.v2+json')


def _registry_layers(port, name, tag):
    """The compressed layer digests a consumer pulling this tag would fetch, in order."""
    def get(reference):
        request = urllib.request.Request(
            f'http://127.0.0.1:{port}/v2/{name}/manifests/{reference}', headers={'Accept': MANIFESTS})
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    manifest = get(tag)
    if 'manifests' in manifest:  # An index: take the image for this host.
        manifest = get(manifest['manifests'][0]['digest'])
    return [layer['digest'] for layer in manifest['layers']]


def test_a_rebuild_without_a_builder_cache_reuses_the_published_images_tool_layers(tmp_path):
    """#203: a new release builds on a fresh runner, with only the last release's image as cache.

    The first image is pushed to a registry the way a release is, the builder cache is cleared
    to stand for the fresh runner, and the second build takes the pushed image as `cache_from`.
    Every tool layer must come out with the same digest a consumer pulls; only the library layer
    (the changed input) may differ.
    """
    wheels = ROOT / 'dist/wheels'
    root_wheel, = wheels.glob('livingproof-*.whl')
    version = root_wheel.name.split('-')[1]
    probe = wheels / 'cross-release-probe.txt'
    name = 'livingproof'
    container = f'livingproof-cache-registry-{os.getpid()}'
    second = 'livingproof-development:cross-release-probe'
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    first_ref, second_ref = (f'127.0.0.1:{port}/{name}:{tag}' for tag in ('first', 'second'))
    subprocess.run(['docker', 'run', '-d', '--rm', '--name', container, '-p', f'127.0.0.1:{port}:5000',
                    REGISTRY_IMAGE], check=True, capture_output=True, timeout=600)
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(f'http://127.0.0.1:{port}/v2/', timeout=5)
                break
            except OSError:
                time.sleep(1)
        subprocess.run(['docker', 'tag', IMAGE, first_ref], check=True)
        subprocess.run(['docker', 'push', first_ref], check=True, capture_output=True, timeout=1800)
        first_layers = _registry_layers(port, name, 'first')
        subprocess.run(['docker', 'builder', 'prune', '--all', '--force'], check=True,
                       capture_output=True, timeout=600)
        probe.write_text('changes the Living Proof library input only\n')
        try:
            result = subprocess.run(
                ['sh', 'docker/with-build-cache.sh', 'docker', 'compose', '--progress', 'plain',
                 'build', 'development'],
                cwd=ROOT, capture_output=True, text=True, timeout=1800,
                env={**os.environ, 'LIVINGPROOF_DEVELOPMENT_IMAGE': second, 'VERSION': version,
                     'LIVINGPROOF_DEVELOPMENT_CACHE_FROM': first_ref},
            )
        finally:
            probe.unlink()
        log = result.stdout + result.stderr
        artifacts = ROOT / 'artifacts'
        artifacts.mkdir(exist_ok=True)
        (artifacts / 'development-cross-release-build.log').write_text(log)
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
            if index < library[0] and not text.startswith('FROM '):
                assert vertex in cached, f'tool step {index} was rebuilt from scratch: {text}'
        subprocess.run(['docker', 'tag', second, second_ref], check=True)
        subprocess.run(['docker', 'push', second_ref], check=True, capture_output=True, timeout=1800)
        second_layers = _registry_layers(port, name, 'second')
        assert len(second_layers) == len(first_layers)
        assert second_layers[:-1] == first_layers[:-1]
        assert _layers(second)[:-1] == _layers(IMAGE)[:-1]
    finally:
        subprocess.run(['docker', 'rm', '-f', container], check=False, capture_output=True)
        subprocess.run(['docker', 'image', 'rm', second, second_ref, first_ref], check=False,
                       capture_output=True)


def test_a_new_tools_epoch_rebuilds_every_apt_step(tmp_path):
    """#203: reused tool layers refresh once a month. A new TOOLS_EPOCH must miss the cache for
    every apt step, while everything else about the build stays the same."""
    wheels = ROOT / 'dist/wheels'
    root_wheel, = wheels.glob('livingproof-*.whl')
    version = root_wheel.name.split('-')[1]
    tag = 'livingproof-development:tools-epoch-probe'
    epoch = os.environ.get('LIVINGPROOF_TOOLS_EPOCH', '') + '-refresh-probe'
    result = subprocess.run(
        ['docker', 'compose', '--progress', 'plain', 'build', 'development'],
        cwd=ROOT, capture_output=True, text=True, timeout=1800,
        env={**os.environ, 'LIVINGPROOF_DEVELOPMENT_IMAGE': tag, 'VERSION': version,
             'LIVINGPROOF_TOOLS_EPOCH': epoch},
    )
    log = result.stdout + result.stderr
    artifacts = ROOT / 'artifacts'
    artifacts.mkdir(exist_ok=True)
    (artifacts / 'development-tools-epoch-build.log').write_text(log)
    print(log)
    try:
        assert result.returncode == 0
        steps, cached = {}, set()
        for line in log.splitlines():
            if match := re.match(r'#(\d+) \[development\s+(\d+)/\d+\] (.*)$', line):
                steps[int(match[2])] = (match[1], match[3])
            elif match := re.match(r'#(\d+) CACHED$', line):
                cached.add(match[1])
        apt = {index: step for index, step in steps.items()
               if 'install-build-tools.sh' in step[1] or 'disable-ros-apt.sh' in step[1]}
        assert len(apt) >= 4, steps
        for index, (vertex, text) in sorted(apt.items()):
            assert vertex not in cached, f'apt step {index} reused a layer from another epoch: {text}'
    finally:
        subprocess.run(['docker', 'image', 'rm', tag], check=False, capture_output=True)
