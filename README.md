<!-- SPDX-License-Identifier: Apache-2.0 -->
# LivingProof

**[Start here: documentation](https://docs.livingprooflabs.com/livingproof/)**

LivingProof is the thin, installable umbrella command for discovering and using
explicitly installed plugins. It contains no reporting,
grading, robot execution or provider integration implementation.

## From a claim to a portable report

The organization owns the [vision and evidence workflow](https://docs.livingprooflabs.com/vision.html#from-a-requirement-to-the-next-improvement).
LivingProof provides the umbrella command and explicit plugin lifecycle; installed
plugins own their reporting, grading and execution behavior.

## What exists and what is planned

Use the [published manual directory](https://docs.livingprooflabs.com/#published-manuals)
to find each product's current behavior and limits. This repository implements
command discovery, plugin lifecycle and completion; it does not implement robot
execution or evaluator integrations.

### Candidate evaluator integrations

Integration direction belongs to the [organization vision](https://docs.livingprooflabs.com/vision.html).
Candidate integrations are not delivered LivingProof plugins or evidence of
robot safety certification. Product contracts remain with their implementers.

## Get started

Download versioned assets and `SHA256SUMS` from this repository's
[Releases](https://github.com/Living-Proof-Labs/livingproof/releases).
Choose one installation route; plugins must use the same Python environment as
the root command. Ordinary commands never download or install plugins automatically. Explicit
`install`, `plugins versions` and `plugins install` commands use the network as documented below.

| Route | Root command | Reporter plugin |
| --- | --- | --- |
| Debian/Ubuntu | Root `all.deb`, installed with apt | Not offered: Reporter publishes no Debian package; use a virtual environment |
| Python virtual environment | Root wheel or source distribution | Reporter wheel installed into that same virtual environment |
| Container | Versioned root image | Included from the image-only PyPI lock |

### Debian and Ubuntu

Download the root `.deb` and `SHA256SUMS` from the selected Living Proof release
into a fresh `root-release` directory. Common is published only by
[Common](https://github.com/Living-Proof-Labs/livingproof-common/releases), not
republished here. Read the exact required version from the verified root package,
then download that upstream release's `.deb` and checksums separately:

```sh
(cd root-release && sha256sum --ignore-missing -c SHA256SUMS)
common_version=$(dpkg-deb -f ./root-release/livingproof_*_all.deb Depends | sed -n 's/.*python3-livingproof-common (= \([^)]*\)).*/\1/p')
test -n "$common_version"
mkdir common-release
base="https://github.com/Living-Proof-Labs/livingproof-common/releases/download/v${common_version}"
curl -fsSL "$base/SHA256SUMS" -o common-release/SHA256SUMS
curl -fsSL "$base/python3-livingproof-common_${common_version}_all.deb" -o "common-release/python3-livingproof-common_${common_version}_all.deb"
(cd common-release && sha256sum --ignore-missing -c SHA256SUMS)
sudo apt install ./common-release/python3-livingproof-common_*_all.deb ./root-release/livingproof_*_all.deb
livingproof --help
```

The root package is `Architecture: all`, contains pure Python and installed entry-point
metadata, and uses distribution-owned Python and Click. No pip installation into
system Python or private Debian virtual environment is involved.
Use `command -v livingproof` to check which executable your shell selected.

Native CI tests **the same root Debian asset** and a neutral plugin lifecycle fixture
on Debian 12, Debian 13 and Ubuntu 24.04, on amd64 and arm64. Consult each release's
`compatibility-amd64.json` / `compatibility-arm64.json` for actual outcomes rather
than assuming a configured target passed. Unsupported distributions are unverified.

### Python environment

Download Common's wheel and `SHA256SUMS` from its own release into
`common-release`, using the Common version selected in `uv.lock` at the chosen
Living Proof release tag (or the exact Debian dependency above). Verify that
wheel separately before installing; keep the root assets in `root-release`.

```sh
(cd common-release && sha256sum --ignore-missing -c SHA256SUMS)
python3 -m venv .venv
.venv/bin/pip install ./common-release/livingproof_common-*-py3-none-any.whl ./root-release/livingproof-*.whl
.venv/bin/livingproof --help
```

To install the source distribution instead of the root wheel, use the same
checksum-verified release directories. `--find-links` also makes the Common wheel
available to pip's isolated build environment; build isolation stays enabled:

```sh
(cd root-release && sha256sum --ignore-missing -c SHA256SUMS)
.venv/bin/python -m pip install --find-links ./common-release ./common-release/livingproof_common-*-py3-none-any.whl ./root-release/livingproof-*.tar.gz
```

Use Python 3.11 or newer. Plugins are optional and must be installed explicitly
into the same Python environment as the root CLI. Before installing one, check
its own release requirements for compatibility with the selected root and Common
packages; for Reporter, see the
[Reporter installation guide](https://github.com/Living-Proof-Labs/livingproof-reporter).
A plugin release is not guaranteed to support every root release. Separate pipx
or virtual environments cannot discover each other's plugins. No plugin publishes a
Debian package, so plugins need a root installed in a virtual environment.

### Containers

The versioned runtime image `ghcr.io/living-proof-labs/livingproof:VERSION` includes
the root CLI and one set of Living Proof Labs libraries locked together from PyPI:
Common, Reporter, Verifier, Evaluator, Evaluator Run, Evaluator Scenario, Evaluator MCP
(the human-assisted `evaluator-mcp` commands and the `ai-agent` report view), Health
(`livingproof-health` CLI and `livingproof-evaluator-health` advisory evaluator), Worlds (the
world catalog, read offline by id and version), Scenario Parameters (the scenario catalog), Robot, the Unitree G1 and Go1 and Booster T1
robots, Sim and the MuJoCo simulator, which is set up to render offscreen (OSMesa, `MUJOCO_GL=osmesa`).
Other robot implementations and the Gazebo simulator are not yet included (#176). CI stages and verifies
the wheels before installing them offline into the image. The runtime needs no
source checkout, Task, network access or automatic plugin installation. There is no
new `-reporting` variant. Standalone root wheel, source and Debian packages do not
include Reporter, and Reporter publishes no Debian package.
The image prepares the G1, Go1 and T1 assets and sets `LIVINGPROOF_UNITREE_G1_ROOT`,
`LIVINGPROOF_GO1_DATA_ROOT` and `LIVINGPROOF_BOOSTER_T1_ROOT` to them. If you install a different
T1 release on top of the image, unset `LIVINGPROOF_BOOSTER_T1_ROOT` (as for G1) and prepare a fresh
path with `python -m lpl_t1.runtime`, because T1 refuses a root prepared by another release.

Routine releases distribute native amd64/arm64 containers through the public
registry after anonymous digest-pinned checks pass on both architectures. Release
notes list the immutable registry manifest digests and tested platforms; these are
not local Docker image IDs. Copy the root image digest from those notes:

```sh
IMAGE=ghcr.io/living-proof-labs/livingproof@sha256:REPLACE_WITH_RELEASE_MANIFEST_DIGEST
docker pull "$IMAGE"
docker run --rm "$IMAGE" --help
docker run --rm "$IMAGE" report --help
```

For an explicit offline export, pull the selected digest on the target architecture
and run `docker save -o livingproof-offline.tar "$IMAGE"`. Transfer that file and
its checksum to the offline host and use `docker load`. Routine releases no longer
attach image archives; existing release assets remain available unchanged.

The normal entrypoint is `livingproof`. A job container can override it with
`--entrypoint /bin/sh`; CI checks normal and shell/interpreter entrypoint use
separately. Root-only images give missing-plugin guidance for absent plugins.

The optional `ghcr.io/living-proof-labs/livingproof-gazebo:VERSION` image layers
the locked Gazebo Harmonic apt packages from [`docker/gazebo/`](https://github.com/Living-Proof-Labs/livingproof/blob/main/docker/gazebo/README.md)
on top of the released `livingproof:VERSION-development` image ([#440](https://github.com/Living-Proof-Labs/livingproof/issues/440)).
It leaves the runtime and shared development images unchanged, and MuJoCo stays
the suggested runtime. Gazebo robot spawning and the robot model contract remain
paused. `livingproof-gazebo` is published as a multi-arch image for
`linux/amd64` and `linux/arm64` ([#441](https://github.com/Living-Proof-Labs/livingproof/issues/441)).

### Produce a report

See the [Reporter manual](https://github.com/Living-Proof-Labs/livingproof-reporter)
for its released container, supported inputs and reporting commands. Reporter owns
rendering and stored-result semantics. Living Proof discovers explicitly installed
plugins and preserves their command behavior; its own manual does not install or
embed Reporter.

### Shell completion

The installed CLI contains setup and diagnostics; no checkout or README is needed:

```sh
livingproof completion status
```

Enable completion in the **current Bash shell**, even without bash-completion:

```sh
eval "$(livingproof completion bash)"
complete -p livingproof
```

Then try `livingproof rep<TAB>` and `livingproof report <TAB>`.
Completion continues into installed plugins, their options, choices and paths.
It discovers plugins installed later without regenerating the registration and
does not execute command callbacks or install plugins.

The Debian package owns
`/usr/share/bash-completion/completions/livingproof` and recommends
`bash-completion`. Those files alone do **not** enable an existing shell. Stock
Ubuntu/Debian container root startup files leave the framework disabled in plain
non-login `bash`, including a fresh shell after package installation. For a new
shell using the distribution's normal login startup:

```sh
# Run apt as an administrator if bash-completion is missing.
apt install bash-completion
bash --login
```

This lets the framework discover the package-owned registration lazily. For an
already-running shell or a non-login shell, use the current-shell activation
command above. A package installer cannot modify its parent shell. The status
command reports files and gives exact instructions; it cannot inspect whether
functions are loaded in the calling shell.

For a wheel/virtual environment, put the intended executable on `PATH` and use:

```sh
livingproof completion install
```

This explicitly writes only a user registration under
`${BASH_COMPLETION_USER_DIR}/completions`, or
`${XDG_DATA_HOME:-$HOME/.local/share}/bash-completion/completions` by default.
It refuses unrelated existing files and symlinks. It does not install the
framework, request administrator privileges or edit startup files. Future shells
still need the framework loaded, or the current-shell activation command.
`livingproof completion install --remove` removes only the registration it owns.
Debian/pip remove their own package files; a loaded shell function lasts until
exit or `complete -r livingproof`.

For persistent non-login activation without the framework, users may choose to
add `eval "$(livingproof completion bash)"` to their own `.bashrc` themselves.
No Living Proof command edits that file.

For explicit current-session Zsh setup, use
`eval "$(_LIVINGPROOF_COMPLETE=zsh_source livingproof)"` after `compinit`.
For Fish, use `_LIVINGPROOF_COMPLETE=fish_source livingproof | source`.
Only Bash is exercised by the shell tests; other-shell compatibility is not
claimed. Standalone reporter registration belongs to the reporter package.

Tests include actual Readline Tab in default-startup Bash pseudo-terminals,
installation during a running shell, absent/present frameworks, documented
current-shell recovery, automatic login-shell loading, nested plugin completion
and removal. The older adapter tests that explicitly source the framework remain
separate from these startup tests. See
[bash-completion's package guidance](https://sources.debian.org/src/bash-completion/1:2.16.0-7/README.md/)
and [Click's completion protocol](https://click.palletsprojects.com/en/stable/shell-completion/).

## Develop and contribute

The `task dev:*` commands call `docker compose`, so the host needs the Docker
Compose plugin (`docker compose version`) in addition to Docker. If the default
HTTPS Debian source of the packaging and runtime stages is unreachable, set `APT_MIRROR` (for example
`APT_MIRROR=https://cloudfront.debian.net task dev:build`); the Ubuntu ROS 2 Jazzy
development stage keeps its Ubuntu sources and disables the packages.ros.org one. The default
devcontainer pulls the released image pinned by digest instead of building it. `HTTP_PROXY`, `HTTPS_PROXY`
and `NO_PROXY` (and the lowercase forms) are passed into the development
container when they are set. For a TLS-intercepting proxy, point `DEV_CA_BUNDLE`
at a PEM certificate file (`DEV_CA_BUNDLE=/path/to/proxy-ca.pem task dev:verify`).
The container trusts that certificate for uv, git and Python builds only when
the file contains one, and keeps the combined bundle in a private file. When a
proxy is set, loopback addresses stay out of that proxy.

Use [the contributor guide](docs/development.md) for Docker, devcontainer, Task,
installed smoke tests and release handling. The pinned shared baseline is
[the working agreement](AGENTS.md).
Read [the plugin contract](docs/plugins.md) before adding a plugin. Keep the root
small and link versioned ecosystem documentation rather than copying it here.

Original tooling, reusable examples, and written content are [Apache-2.0](LICENSE).

## Identify the build being tested

Run `livingproof --version` and include both lines in problem reports. The first
line identifies this tool's source/build; the second reports installed PEP 440
package metadata and whether identity came from a live checkout or recorded build.

```sh
livingproof --version
livingproof report --version
livingproof-reporter --version
```

Root uses released [livingproof-common](https://github.com/Living-Proof-Labs/livingproof-common/releases)
with its own package directory. Nested reporting retains the reporter's identity;
common's library version is never substituted for either consumer. A development
install of the reporter is explicit: `task plugin:install` runs
`livingproof plugins install livingproof-reporter`.

A clean exact release tag displays X.Y.Z. Development output includes release
base, commit distance/hash, bounded public branch label and clean/dirty state.
Editable installs update dirty state without reinstalling. Dirty state is not a
digest of uncommitted content. Missing Git, empty, shallow and untagged history
are explicit. Only approved public-origin tracking branches are eligible for
named labels; other local branches stay `local` or `detached`. Installed artifacts
retain their own build snapshot without Git and ignore the caller's directory.

Hatch-VCS still supplies PEP 440 package metadata; the shared library supplies
source identity. The build requirement and committed uv lock select the Common release.
Packaging stages only Common's verified wheel as an internal offline image/build
input; neither Common artifact is attached to Living Proof releases. Root's Debian
`Depends` version comes from the same lock without downloading Common's `.deb`.
Installed-consumer tests fetch Common's wheel and `.deb` from the exact immutable
upstream release and verify release asset digests, checksums and the wheel lock hash.
Build staging still reads that release's metadata and checksum file to verify the
wheel. Install the upstream Common `.deb` alongside root's `.deb`; no apt repository
or PyPI availability is assumed. Runtime commands never download or install dependencies.

## Explicit plugin management

```sh
livingproof plugins versions livingproof-reporter
livingproof plugins versions livingproof-reporter --limit 120
livingproof plugins install livingproof-reporter --version 2.0.0 --dry-run
livingproof plugins install livingproof-reporter --version 2.0.0
livingproof plugins status
livingproof plugins status livingproof-reporter
```

Installation defaults to GitHub's latest published stable release. Version lists
include prereleases and release titles, default to 20 entries, and automatically
page for larger limits. A pin selects an exact published `vVERSION` tag and can
upgrade or downgrade. Repeating an install reconciles the requested packages.
Existing root and reporter `--version` options still print build identity.

Only recognized plugins are accepted. Assets come from the release API for
`Living-Proof-Labs/livingproof-reporter`; any declared common
library dependency comes from `Living-Proof-Labs/livingproof-common`. Every
selected artifact must have one matching published `SHA256SUMS` entry. Checksums
protect integrity against the trusted release record, not a compromised publisher.
The manager checks package identity, version and wheel/Python compatibility
before installation. An incompatible root/common requirement fails before package
mutation. Common is supplied even when already installed.

A root in a virtual environment uses that interpreter's pip, or uv when the
environment has no pip, including on Debian. A root owned by the `livingproof`
Debian package is refused, because no plugin publishes a Debian package. Other
contexts fail with migration instructions; there is no system pip fallback or
PEP 668 override. Create a virtual environment with `python3 -m venv ENV` and
install the root wheel there, then invoke `ENV/bin/livingproof`. Normal Python
dependencies use the installer's configured package index. No repository
configuration or credentials are changed. Anonymous API access needs
no credentials. Automated test environments may supply an existing read-only
`LIVINGPROOF_GITHUB_TOKEN` to avoid the anonymous API rate limit; it is sent only
to api.github.com, never to release download hosts.

The explicit install command prints all verified artifacts, target and operation
before mutation, never prompts, never invokes sudo and never handles passwords.
`--dry-run` downloads and verifies but does not install; when neither pip nor uv
is available it still shows the verified plan and warns that installing would fail. Ordinary commands, help and completion never install or
fetch anything. `status` reads local metadata and checks that discovered plugins
load; without an argument it lists every recognized plugin with its local
installation status and version (exiting 0 even when plugins are not installed),
and with a plugin name it reports that package's actual local version and exits 1
when absent or unusable (never a release lookup).

Exit codes are 0 for success, 1 for absent/broken plugins or operational failures,
and 2 for invalid arguments. Release requests retry HTTP 502, 503 and 504 and
transient connection failures with bounded backoff, then stop with the same error.
Other statuses, including an unknown version or an access restriction, fail
immediately. Network failures, rate limits, unavailable assets and checksum
failures abort before installation. Temporary downloads are removed.
Package-manager failures can leave partial dependency changes: inspect `plugins
status`, fix the reported package-manager problem, and explicitly retry. Remove a
virtual environment reporter with `ENV/bin/python -m pip uninstall livingproof-reporter`.
Keep common while root still requires it. Restart the command after installation;
plugin discovery and completion use the newly installed entry point.

## Executable user journeys and browsable documentation

See the [verification and documentation guide](docs/verification.md) for the small
[installed-user scenario pilot](tests/features/installed.feature), generated Click
reference, actual scenario outcomes and independent-review commands. Run `task docs`
after building and exercising the candidate images to browse
`artifacts/docs/html/index.html`, or download the linked documentation artifact from
[the CI run](https://github.com/Living-Proof-Labs/livingproof/actions/workflows/verify.yml).

## Install a Python library from PyPI

In the dedicated virtualenv running Living Proof (with pip installed), run:

```sh
livingproof install livingproof-reporter=2.0.0 livingproof-common=1.0.86
livingproof install more-itertools
```

Each spec is `NAME=VERSION` (a single `=`, any normalized Python distribution
name and an exact PEP 440 version) or a bare `NAME` for the latest released
version. All specs are resolved and checked as one plan, so packages that only
fit together can be installed together. `==`, version ranges (`>=`, `<=`, `~=`,
`!=`, `<`, `>`), wildcards, URLs, paths and extras are refused with a hint to
use `NAME=VERSION`; this keeps the exact versions behind a report unambiguous.
After installing, the command prints the exact version installed for each package
(a bare name reports the version it resolved to); add `--json` for
`{"installed": [{"name": ..., "version": ..., "wheel": ..., "sha256": ...}]}`. Libraries need no
registration; installed plugin entry points are
still discovered automatically. The command resolves wheels from canonical PyPI, preserves unrelated
installed versions, and checks the active base requirements of all retained
packages (including Living Proof) before changing the environment. If a request
conflicts, use a separate compatible virtualenv; this command does not upgrade
unrelated packages to make it fit.

The target is always resolved from PyPI, even when its installed version matches.
The real target wheel replaces unknown local same-version bytes; its active
requirements govern the plan. An unpublished local version cannot count as a
successful PyPI installation. Unrelated retained packages are not reinstalled.
The selected wheels are downloaded and SHA-256 checked before installation.
Installation uses only that local hash-locked plan, without a second resolution.
No matching wheel, malformed metadata, an active direct-URL requirement, or an
incompatible plan is an error before installation. System Python and virtualenvs
including system packages are unsupported. Previously selected optional extras
are not recorded by Python package metadata; environments relying on such extra
constraints need their own lock-based installer instead. Use an idle virtualenv:
the command detects metadata changes during planning but cannot lock out another
package manager. Ordinary disk or process failures during pip's final install
are not transactional and have no automatic rollback.

The existing `livingproof plugins install` command retains its GitHub-release
behavior, including its version selection. It is not the new generic PyPI command.

### Install local wheel artifacts offline

To install one or more locally built Python wheels offline (for example, in a
container with `--network none`), pass repeatable `--artifact PATH` options with
the build's `--checksums SHA256SUMS`:

```sh
livingproof install --artifact /mnt/dist/candidate.whl --checksums /mnt/dist/SHA256SUMS --json
```

Each wheel is verified against `SHA256SUMS`, checked for interpreter tag
compatibility and metadata identity, and planned together with all retained
packages before mutating the virtualenv. Positional `SPEC` arguments, URLs,
source archives, duplicate distributions, and missing or conflicting
dependencies are refused before any package is installed.

`SHA256SUMS` proves the wheels are the bytes the build listed; it does not prove
who built them. Supply a checksums file that came from the build you trust.
