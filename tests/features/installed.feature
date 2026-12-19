# SPDX-License-Identifier: Apache-2.0
Feature: Use the installed Living Proof Labs command home
  These examples run packaged wheels in fresh containers with networking disabled.
  A neutral test plugin is installed only inside disposable test containers.

  Scenario: Root help teaches the available command families
    Given the runtime installed image
    When I run "livingproof --help"
    Then the exit status is 0
    And the output contains "report"
    And the output contains "verifier"
    And the output contains "plugins"
    And the output contains "livingproof completion status"

  Scenario: Installed reporting plugin exposes its normal command
    Given the runtime installed image
    When I run "livingproof report --help"
    Then the exit status is 0
    And the output contains "Usage:"

  Scenario: Installed root discovers a neutral packaged plugin
    Given the fixture installed image
    When I run "livingproof fixture --mode beta"
    Then the exit status is 0
    And the output contains "beta"

  Scenario: Invalid plugin choice fails with useful command usage
    Given the fixture installed image
    When I run "livingproof fixture --mode invalid"
    Then the exit status is 2
    And the output contains "Invalid value"
    And the output contains "--help"

  Scenario: Plugin status reports the locked reporting version offline
    Given the runtime installed image
    When I run "livingproof plugins status"
    Then the exit status is 0
    And the overview reports the locked Reporter version
    When I run "livingproof plugins status livingproof-reporter"
    Then the exit status is 0
    And the named status reports the locked Reporter version

  Scenario: Installed verifier exposes its normal command
    Given the runtime installed image
    When I run "livingproof verifier --help"
    Then the exit status is 0
    And the output contains "Usage: livingproof verifier"
    And the output contains "run"
    When I run "livingproof plugins status livingproof-verifier"
    Then the exit status is 0
    And the named status reports the locked Verifier version

  Scenario: Installed robot exposes its normal command
    Given the runtime installed image
    When I run "livingproof robot --help"
    Then the exit status is 0
    And the output contains "Usage: livingproof robot"
    And the output contains "probe-fake"
    When I run "livingproof plugins status livingproof-robot"
    Then the exit status is 0
    And the named status reports the locked Robot version

  Scenario: Installed sim exposes its normal command
    Given the runtime installed image
    When I run "livingproof sim --help"
    Then the exit status is 0
    And the output contains "Usage: livingproof sim"
    And the output contains "probe-fake"
    When I run "livingproof plugins status livingproof-sim"
    Then the exit status is 0
    And the named status reports the locked Sim version

  Scenario: The simulator renders a MuJoCo scene offscreen without a display
    Given the runtime installed image
    When I render a small MuJoCo scene offscreen
    Then the exit status is 0
    And the output contains "rendered 64x48 non-blank pixels"

  Scenario: Each Living Proof Labs library in the image imports offline
    Given the runtime installed image
    When I import every module of each of these distributions
      | distribution                   |
      | livingproof-common             |
      | livingproof-reporter           |
      | livingproof-verifier           |
      | livingproof-results            |
      | livingproof-results-github-actions |
      | livingproof-robot              |
      | livingproof-sim                |
      | livingproof-evaluator          |
      | livingproof-evaluator-run      |
      | livingproof-evaluator-scenario |
      | livingproof-sim-mujoco         |
      | livingproof-unitree-g1         |
      | livingproof-unitree-go1        |
      | livingproof-booster-t1         |
      | livingproof-worlds             |
      | livingproof-scenario-parameters |
    Then the exit status is 0
    And the output reports each of them at its locked version

  Scenario: The runtime image resolves the G1 robot and the MuJoCo simulator by name
    Given the runtime installed image
    When I resolve the g1 robot and the mujoco simulator by entry-point name
    Then the exit status is 0
    And the output contains "resolved g1"
    And the output contains "resolved go1"
    And the output contains "resolved t1"
    And the output contains "running as uid"
    And the output contains "loaded policy runner g1"
    And the output contains "loaded policy runner go1"
    And the output contains "loaded policy runner t1"
    And the output contains "resolved mujoco"
    And the output contains "resolved mock robot"
    And the output contains "resolved mock simulator"
    And the output contains "g1 model file"
    And the output contains "g1 policy file"
