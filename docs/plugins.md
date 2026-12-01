<!-- SPDX-License-Identifier: Apache-2.0 -->
# Installed capability plugins

A distribution registers a Click Command (including Group) directly:

```toml
[project.entry-points."livingproof.capability.commands"]
report = "livingproof_capability_report.cli:report"
```

This maps `livingproof capability report` to the original command object, preserving
its options, nested commands, errors and exit codes. No umbrella import or dependency
is needed in the plugin. Python's installed distribution metadata is the discovery
mechanism; no separate shared-contracts package is required.

Names must match `[a-z][a-z0-9-]*`; invalid names are ignored. Names are listed in
sorted order. Duplicate providers for a name fail explicitly when selected, even
if both point to the same object; installation order never chooses a winner.
Group help reads metadata without importing plugin code. A plugin imports only
when selected (including its help/completion), and must expose a Click Command.
Load failures become concise Click errors; they do not break root/group help.
The reserved missing-plugin guidance for `report` disappears when it is installed.
Unknown names retain Click's normal usage error.

Installed plugin code runs with the user's privileges. Install trusted packages
explicitly. Discovery performs no network access, installation or arbitrary file
loading. Dependencies and upgrades remain the user's package-manager decision.
This first contract provides capability commands only; broader command namespaces
and provider orchestration should follow demonstrated needs.

## Offline Verifier build candidate (development only)

`livingproof plugins install capability-verifier --candidate candidate.json
--manifest-sha256 <approved-manifest-sha256> --source-commit <40-character-commit>
--version <exact-wheel-version>` installs a local build in the current virtual
 environment. Add `--dry-run` to verify the complete plan without installing.
This does not register Verifier as an installable published release or change
Reporter/Debian installation. No network or dependency resolution occurs.

The build owner supplies and independently checks the manifest digest and source
commit. The manifest binds that source claim to exact wheel bytes; the installer
does not prove that an arbitrary wheel was built from that source. Do not compute
a new manifest hash at consumption time and treat it as independent provenance.

The manifest format is `livingproof-verifier-candidate-1`, with `source_commit`,
`version`, and a `packages` array. Each package has canonical `name` and exact
`version`. A package not already installed needs `wheel` (a filename adjacent to
the manifest) and `sha256`. If a dependency uses a direct URL, its locked entry
also needs the exact `source` URL from the requiring wheel's metadata. All active
transitive requirements must be represented and compatible; extras are refused.
The candidate's name is `capability-verifier`, and its version must equal `version`.
Symlink wheels, path traversal, mismatched hashes/identities, missing dependencies,
and incompatible installed versions are refused before pip is invoked. Matching
inherited packages, including Common, need no local wheel and are not fetched or
reinstalled. A repeated candidate is skipped only when installed direct-URL
metadata also proves its exact wheel hash. Approved bytes are staged privately;
pip receives only those files with `--no-index --no-deps` and no user pip config.

This prerequisite does not supply Verifier's production runtime wheelhouse.
Current Verifier additionally needs its pinned simulator and full Python 3.12
platform-specific dependency closure. Simulator v3.2.5's published wheelhouse is
built for Python 3.11/AMD64 and cannot be adopted as a Python 3.12/multiarchitecture
bundle. Its portable wheel still declares Common by URL and scenario parameters
by a Git reference. The producer must provide verified compatible wheels and a
source-bound manifest before the executor can adopt this command; do not substitute
a development version for a published release or bypass dependency checks.
