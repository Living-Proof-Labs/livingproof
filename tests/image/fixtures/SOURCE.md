# Image test fixtures

`hallway-open.json` is a byte copy of `worlds/hallway-open/0.1.0/world.json` in
[livingproof-worlds](https://github.com/Living-Proof-Labs/livingproof-worlds) at
`991ffeaf476af138cdee3d934d792640bbc6ceac` (sha256
`d60bb8aa6a72c8403fb6674cc9d803962c1484bc3e163527988e8c57ccec775c`). The image tests pass it to
the MuJoCo simulator and to the walk-hallway trial, and the scenario evaluator grades a trial only
on the world with that sha256.
