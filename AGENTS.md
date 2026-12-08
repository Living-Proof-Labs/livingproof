<!-- SPDX-License-Identifier: Apache-2.0 -->
# Working agreement

Read and apply
<!-- renovate: guidelines -->
[collaboration-guidelines v9.12.0](https://github.com/Living-Proof-Labs/collaboration-guidelines/blob/v9.12.0/AGENTS.md)
and relevant linked procedures at that version.

Local additions: use isolated checkouts and focused draft PRs. Run `task setup`
and `task verify`, then installed-package smoke checks. Keep this package thin:
no report implementation, provider credentials, automatic installation or downloads during ordinary commands. Explicit `plugins install`
and read-only `plugins versions` are authorized network operations (issue #3);
installation must remain user-initiated and checksum-verified.
Use an authorized GitHub identity for repository writes.

Documentation adoption uses v9.12.0 resolved to
afdfb2929f532551b99996e3fbfb6df61b2bd8df. Current rendered manuals,
documentation home and source-directory links are reading-navigation exceptions
only; executable dependencies and release workflows retain their existing pins.

Release exception to the pinned shared maintenance-release default (#204): a merge that
changes only the development-container image pin in `.devcontainer/devcontainer.json` runs
normal verification but does not cut a release (`tools/release_boundary.py`). Each release
publishes a new development image and Renovate then bumps that pin, so releasing for it looped
and kept main moving, which made the Pages deploy skip as stale. Any other change, including
other edits to that file, still releases.
