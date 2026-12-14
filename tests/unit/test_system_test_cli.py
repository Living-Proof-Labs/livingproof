# SPDX-License-Identifier: Apache-2.0
import tomllib
from types import SimpleNamespace

import pytest
from click.testing import CliRunner
from livingproof import cli, system_test


def run(*args):
    return CliRunner().invoke(cli.main, ["system-test", *args])


def test_plan_runs_the_three_mock_cases_unless_the_caller_expects_a_verdict():
    assert system_test.plan_cases() == {"include": [
        {"mock": "pass", "verdict": "PASS"},
        {"mock": "fail", "verdict": "FAIL"},
        {"mock": "advisory", "verdict": "INCONCLUSIVE"},
    ]}
    assert system_test.plan_cases(sim="mujoco", expected="PASS") == {
        "include": [{"mock": "pass", "verdict": "PASS"}]}
    assert system_test.plan_cases(expected="FAIL") == {
        "include": [{"mock": "pass", "verdict": "FAIL"}]}


@pytest.mark.parametrize("expected", ["", "pass", "MAYBE"])
def test_plan_rejects_a_real_simulator_without_a_valid_expected_verdict(expected):
    result = run("plan", "--sim", "mujoco", "--expected", expected)
    assert result.exit_code == 1
    assert "mujoco" in result.output


def test_plan_prints_the_matrix_as_compact_json():
    result = run("plan", "--sim", "mujoco", "--expected", "PASS")
    assert result.exit_code == 0
    assert result.output == '{"include":[{"mock":"pass","verdict":"PASS"}]}\n'
    assert run("plan").output.startswith('{"include":[{"mock":"pass","verdict":"PASS"},{"mock":"fail"')


def test_require_verifier_compares_the_installed_version(monkeypatch):
    monkeypatch.setattr(system_test, "version", lambda name: "11.3.1")
    ok = run("require-verifier", "--expected", "11.3.1")
    assert (ok.exit_code, ok.output) == (0, "11.3.1\n")
    bad = run("require-verifier", "--expected", "11.4.0")
    assert bad.exit_code == 1
    assert "'11.3.1'" in bad.output and "'11.4.0'" in bad.output


def test_require_verifier_fails_when_the_verifier_is_not_installed():
    result = run("require-verifier", "--expected", "0.0.0-no-such-version")
    assert result.exit_code == 1


def test_require_simulator_needs_a_matching_entry_point(monkeypatch):
    monkeypatch.setattr(system_test, "entry_points", lambda *, group: [
        SimpleNamespace(name="mock"), SimpleNamespace(name="mujoco")] if group == "livingproof.sims" else [])
    assert run("require-simulator", "--sim", "mujoco").exit_code == 0
    missing = run("require-simulator", "--sim", "gazebo")
    assert missing.exit_code == 1
    assert "gazebo" in missing.output and "mujoco" in missing.output


def test_stage_inputs_resolves_the_callers_files_inside_the_inputs_folder(tmp_path):
    root = tmp_path / "inputs"
    (root / "configs").mkdir(parents=True)
    (root / "configs/g1.json").write_text("{}")
    (root / "evals").mkdir()
    (root / "evals/a.json").write_text("{}")
    (root / "evals/b.json").write_text("{}")
    result = run("stage-inputs", "--root", str(root), "--config", "configs/g1.json",
                 "--evaluators", "evals/a.json evals/b.json")
    assert result.exit_code == 0, result.output
    base = root.resolve()
    assert result.output == (
        f"config={base}/configs/g1.json\nevaluators={base}/evals/a.json {base}/evals/b.json\n")


def test_stage_inputs_without_a_request_stages_nothing(tmp_path):
    result = run("stage-inputs", "--root", str(tmp_path / "not-downloaded"))
    assert (result.exit_code, result.output) == (0, "config=\nevaluators=\n")


@pytest.mark.parametrize("config", ["../outside.json", "/etc/passwd", "missing.json", "."])
def test_stage_inputs_rejects_paths_outside_or_absent_from_the_inputs_folder(tmp_path, config):
    root = tmp_path / "inputs"
    root.mkdir()
    (tmp_path / "outside.json").write_text("{}")
    result = run("stage-inputs", "--root", str(root), "--config", config)
    assert result.exit_code == 1
    assert "inputs artifact" in result.output


def test_stage_inputs_asks_for_the_artifact_when_none_was_downloaded(tmp_path):
    result = run("stage-inputs", "--root", str(tmp_path / "absent"), "--config", "g1.json")
    assert result.exit_code == 1
    assert "inputs-artifact" in result.output

@pytest.mark.parametrize(
    ("candidate", "needs_group"),
    [("livingproof-evaluator-mcp", True), ("livingproof-verifier", False), ("livingproof", False)],
)
def test_external_candidate_is_included_in_sync_without_changing_image_group(
    tmp_path, candidate, needs_group
):
    project = tmp_path / "pyproject.toml"
    original_group = ["livingproof-verifier>=18; python_version == '3.12'"]
    project.write_text(
        "[dependency-groups]\n"
        'image = ["livingproof-verifier>=18; python_version == \'3.12\'"]\n',
        encoding="utf-8",
    )
    wheel = tmp_path / f"{candidate.replace('-', '_')}-1.0.0-py3-none-any.whl"

    assert system_test._prepare_temp_pyproject(project, candidate, wheel) is needs_group

    amended = tomllib.loads(project.read_text(encoding="utf-8"))
    groups = amended["dependency-groups"]
    assert groups["image"] == original_group
    if needs_group:
        assert groups["system-test-candidate"] == [f"{candidate}; python_version == '3.12'"]
    else:
        assert "system-test-candidate" not in groups
    if candidate != "livingproof":
        assert amended["tool"]["uv"]["sources"][candidate]["path"] == str(wheel)
