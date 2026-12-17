<!-- SPDX-License-Identifier: Apache-2.0 -->
# Working agreement

Read and apply
<!-- renovate: guidelines -->
[collaboration-guidelines v10.0.40](https://github.com/Living-Proof-Labs/collaboration-guidelines/blob/v10.0.40/AGENTS.md)
and relevant linked procedures at that version.

Local additions: use isolated checkouts and focused draft PRs. Run `task setup`
and `task verify`, then installed-package smoke checks. Keep this package thin:
no report implementation, provider credentials, automatic installation or downloads during ordinary commands. Explicit `plugins install`
and read-only `plugins versions` are authorized network operations (issue #3);
installation must remain user-initiated and checksum-verified.
Use an authorized GitHub identity for repository writes.

Documentation adoption uses the version linked above. Current rendered manuals,
documentation home and source-directory links are reading-navigation exceptions
only; executable dependencies and release workflows retain their existing pins.

Release exception to the pinned shared maintenance-release default (#204): a
merge that changes only the development image pin in
`.devcontainer/devcontainer.json` or the default runtime tag and digest in
`.github/actions/system-test/system_test.py` runs normal verification without
cutting a release (`tools/release_boundary.py`). Releasing for an already
published image pin creates another image bump and can keep main moving enough
for Pages deployment to be skipped as stale. Any other change still releases.
