# Publish Living Proof to PyPI

After an ordinary, protected-main release, the terminal GitHub verification run
must have published and checked the original immutable release and passed
anonymous public consumption on both native architectures. The PyPI relay
automatically queues the existing `publish-pypi.yml` workflow with the exact
tag, source and GitHub run attempt. It never publishes earlier GitHub releases
through 2.2.7, PR builds, or fabricated versions. The tagged source must
already contain the dispatch workflow, so a pre-enrollment run finishing
after activation cannot queue a backfill.

The read-only preparation job checks the release, GitHub's asset digests,
`SHA256SUMS`, the embedded wheel provenance, and the clean standalone wheel
and source installation. The optional Capability Report remains outside the
standalone distribution. The isolated upload job rechecks the exact original
wheel and source archive from the same run. It calls PyPA directly using
only the `pypi` environment's Trusted Publisher for
`Living-Proof-Labs/livingproof` / `publish-pypi.yml`. Debian and GHCR outputs
continue through the existing release, independently of the PyPI handoff.

Before retrying a failed publication, compare PyPI's files to the exact
GitHub hashes. If both match, do not retry. For a partial release or different
hash, investigate rather than skipping existing files. If neither file is
present, a transient failure may be retried in the original receiver
while its artifact remains available. A workflow fix applies to the next
ordinary verified release, not to a rerun of the faulty revision.
