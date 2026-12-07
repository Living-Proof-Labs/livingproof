# SPDX-License-Identifier: Apache-2.0
Feature: Use the installed Living Proof Labs command home
  These examples run packaged wheels in fresh containers with networking disabled.
  A neutral test plugin is installed only inside disposable test containers.

  Scenario: Root help teaches the available command families
    Given the runtime installed image
    When I run "livingproof --help"
    Then the exit status is 0
    And the output contains "capability"
    And the output contains "plugins"
    And the output contains "livingproof completion status"

  Scenario: Installed reporting plugin exposes its normal command
    Given the runtime installed image
    When I run "livingproof capability report --help"
    Then the exit status is 0
    And the output contains "Usage:"

  Scenario: Installed root discovers a neutral packaged plugin
    Given the fixture installed image
    When I run "livingproof capability fixture --mode beta"
    Then the exit status is 0
    And the output contains "beta"

  Scenario: Invalid plugin choice fails with useful command usage
    Given the fixture installed image
    When I run "livingproof capability fixture --mode invalid"
    Then the exit status is 2
    And the output contains "Invalid value"
    And the output contains "--help"

  Scenario: Plugin status reports the locked reporting version offline
    Given the runtime installed image
    When I run "livingproof plugins status"
    Then the exit status is 0
    And the overview reports the locked Reporter version
    When I run "livingproof plugins status livingproof-capability-report"
    Then the exit status is 0
    And the named status reports the locked Reporter version

  Scenario: Installed verifier exposes its normal command
    Given the runtime installed image
    When I run "livingproof capability verify --help"
    Then the exit status is 0
    And the output contains "Usage: livingproof capability verify"
    And the output contains "run"
    When I run "livingproof plugins status livingproof-verifier"
    Then the exit status is 0
    And the named status reports the locked Verifier version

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
      | livingproof-capability-report  |
      | livingproof-verifier           |
      | livingproof-evaluator          |
      | livingproof-evaluator-run      |
      | livingproof-evaluator-scenario |
      | livingproof-sim-mujoco         |
    Then the exit status is 0
    And the output reports each of them at its locked version
