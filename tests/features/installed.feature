# SPDX-License-Identifier: Apache-2.0
Feature: Use the installed Living Proof Labs command home
  These examples run packaged wheels in fresh containers with networking disabled.
  A neutral test plugin is installed only inside disposable test containers.

  Scenario: Root help teaches the available command families
    Given the root-only installed image
    When I run "livingproof --help"
    Then the exit status is 0
    And the output contains "capability"
    And the output contains "plugins"
    And the output contains "livingproof completion status"

  Scenario: Missing reporting plugin explains an explicit next step
    Given the root-only installed image
    When I run "livingproof capability report --help"
    Then the exit status is 1
    And the output contains "livingproof plugins install livingproof-capability-report"
    And the output contains "No packages are installed automatically"
    When I run "livingproof plugins install --help"
    Then the exit status is 0
    And the output contains "--version"

  Scenario: Installed root discovers a neutral packaged plugin
    Given the fixture installed image
    When I run "livingproof capability fixture --mode beta"
    Then the exit status is 0
    And the output contains "1.0.0 beta"

  Scenario: Invalid plugin choice fails with useful command usage
    Given the fixture installed image
    When I run "livingproof capability fixture --mode invalid"
    Then the exit status is 2
    And the output contains "Invalid value"
    And the output contains "--help"

  Scenario: Plugin status overview reports missing plugins offline
    Given the root-only installed image
    When I run "livingproof plugins status"
    Then the exit status is 0
    And the output contains "livingproof-capability-report: not installed"
    When I run "livingproof plugins status livingproof-capability-report"
    Then the exit status is 1
    And the output contains "not installed"
