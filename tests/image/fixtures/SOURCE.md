# Image test fixtures

`hallway-open.json` is a byte copy of `worlds/hallway-open/0.2.0/world.json` in
[livingproof-worlds](https://github.com/Living-Proof-Labs/livingproof-worlds) at v2.0.0,
`c8dc39c0855119acb9571772ed76d940c6829729` (sha256
`fe8c81dc891c91f5793529eccd4604e18dc3fdd817293416287e133bb8a7db61`). The image tests pass it to
the MuJoCo simulator and to the walk-hallway 0.2.0 trial. The scenario evaluator reads the same bytes
back through its `--worlds-root` and checks them against the sha256 the verifier recorded.
