# Image test fixtures

`hallway-open.json` is a byte copy of `worlds/hallway-open/0.2.0/world.json` in
[livingproof-worlds](https://github.com/Living-Proof-Labs/livingproof-worlds) at v2.0.0,
`c8dc39c0855119acb9571772ed76d940c6829729` (sha256
`fe8c81dc891c91f5793529eccd4604e18dc3fdd817293416287e133bb8a7db61`). The image tests pass it to
the MuJoCo simulator probe and check that `livingproof-worlds` still ships `hallway-open 0.2.0`.

`hallway-open-0.9.0.json` is a byte copy of `worlds/hallway-open/0.9.0/world.json` in
[livingproof-worlds](https://github.com/Living-Proof-Labs/livingproof-worlds) at v2.7.8,
`8abd12886d27443bcdf8a4f7d66c32be10382bde` (sha256
`36af7849fcd1b51740f11c5b3298e50f31074982340eec0f24d376755edb865a`). The image tests pass it to
the MuJoCo simulator and to the `walk-hallway 0.3.0` trial (`livingproof-scenario-parameters`
6.0.1, world contract 0.6.0 `finish-line`). The scenario evaluator reads the same bytes back
through its `--worlds-root` and checks them against the sha256 the verifier recorded.
