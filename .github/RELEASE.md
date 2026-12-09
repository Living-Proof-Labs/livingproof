<!-- SPDX-License-Identifier: Apache-2.0 -->
# Release operation

Native amd64 and arm64 CI requires wheel/source and a root-only container image.
The portable Debian package is an optional release asset. Root wheelhouse dependencies retain locked checksums; neutral plugin packages
are test-only and never published.

Both native CPU architectures must test the same amd64-built candidate with the
local neutral plugin `.deb` on Debian 12, Debian 13 and Ubuntu 24.04. Any missing
or failed Debian build or test warns and omits the Debian asset from the immutable
release; it does not block Python or container publication. Required pytest cases
are ingested into GitHub Checks; the actual devcontainer lifecycle is a separate
gate. Verification must pass before the shared semantic-release workflow at
v4.0.0 creates a draft. Release-version packages are rebuilt and tested. The same
saved root images are transferred through 14-day CI artifacts, pushed with the
existing workflow token, and combined into a version-specific root manifest.
No new reporting variant is published.
Fresh native amd64 and arm64 runners use empty Docker credential configurations
to pull immutable registry digests and exercise installed packages and entrypoints.
Publication depends on both registry-consumption jobs succeeding.

Only wheels, source archives, Debian packages, compatibility reports, registry
identity/run instructions and their checksums are attached to routine releases.
Release notes include the verified digests, platforms and copy/paste commands.
Public package consumption subsequently repeats the installed tests, fetching
containers through those digest references instead of public archive attachments.
Internal CI image archives remain available for exact build/test/publish transfers.
Offline image exports are an explicit consumer operation, not routine duplication.

Use only the existing workflow token. Do not change package visibility, Actions
access, security settings or grants to recover a failed registry step without
exact approval. Report the exact package/repository and failed operation. Registry
failure leaves the release draft unpublished; inspect the failed jobs and existing
registry tags before recovery. Do not delete existing releases, assets, manifests
or layers. Candidate artifact expiry does not authorize registry cleanup.

A failed prepublication build leaves a draft. Inspect it before recovery, reuse it,
and never retarget published tags or overwrite public assets. Generated release
notes stay on GitHub. Follow the
[shared release procedure](https://github.com/Living-Proof-Labs/collaboration-guidelines/blob/v4.0.0/docs/releases.md).
Old wheel/source-only releases remain unchanged. The separate PyPI workflow
verifies and uploads the exact released wheel and source archive.

## Released manual delivery

The unversioned verification and draft package builds produce development previews.
After package/image finalization and public consumption pass, the read-only stable-manual job
checks out the exact release tag, verifies equality with the verified workflow commit,
and requires a published, stable, immutable release. It rebuilds the manual using the
tested versioned wheel, saved images and scenario results, then runs browser checks.
The visible manual identity and build record contain the same release version and tag.
Pages retains its serialized latest-release check: a run deploys only when its own tag is still the
latest release tag at its commit, so stale runs cannot replace the manual and a non-releasing
commit landing mid-run (a devcontainer pin bump) cannot leave the latest release unpublished.

For a delivery-only failure, rerun the failed documentation job from the original
successful release run while its one-day Pages artifact still exists. If the
builder failed, rerun that failed job while its 14-day package and scenario
artifacts exist; each builder attempt creates a distinct Pages artifact.
Builder recovery reads the same release and tag without rerunning semantic-release or uploading
release assets. Expired artifacts, an unavailable release, a dirty source tree or a
mismatched tag/version/commit fail closed. Recover draft package/image failures using
the existing procedure above; do not retag or republish to repair documentation.
No tags are backfilled and no existing release assets are changed by this migration.

## Upstream Common inputs

Living Proof publishes only its own wheel, source archive and optional Debian package,
plus compatibility/registry evidence and SHA256SUMS. Common's wheel remains an
internal verified build input for offline images; neither Common package is
republished. `task package` and `task test:installed` stage Common's exact locked PyPI wheel.
Only the optional `task test:debian` fetches Common's Debian package from its
immutable GitHub release, checking upstream asset digests and checksums before apt
consumption.
Root Debian Depends is derived from the same uv.lock selection. Release metadata
and checksum lookups still occur when staging Common; removing its Debian build
input does not remove all network requests.
