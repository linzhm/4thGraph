# Stage 1 provenance research

This snapshot preserves the BN254 and BLS12-381 experiments for the separate Stage 1 index. Its parent is canonical `spv-token/develop` at `e4ea7467bb75ccf4091c9a3dad8b7b6fb4516e70`. The original lab head is `7535ed60209091fb0a4c0dcbb0a471590af5492d`. This branch carries selected original blobs. The original research history is held in the local Git bundle.

| Path | Evidence |
| --- | --- |
| [`forth/`](forth/) and [`flat/`](flat/) | Forth predicates, typed lowering and the signed transaction relations for split BN254 recursion, whole ancestry and independent per-hop proofs |
| [`p23/native381/`](p23/native381/) and [`p23/phase1bridge/`](p23/phase1bridge/) | Native BLS12-381 recursive circuits, Cardano phase-one importer and pinned gnark phase-two boundary |
| [`p23/native/`](p23/native/) | Circom source for the separate full-ancestry relation that compiled to P24 |
| [`versions/lab-v1/`](versions/lab-v1/) | Small detached proofs, verification-key fingerprints, payment requests, regtest inclusion bytes and selected original measurements |

The snapshot contains no ceremony parameters or key files. The range-vector test needs the original local fixture because those samples contain points from the P23 artifact. Check its original-file hashes and build the verifier from this directory with Go 1.26.8 and Python 3.

```sh
sha256sum -c SOURCE.SHA256
(cd flat && go test -buildvcs=false -mod=readonly -run '^TestBNRepeatKeyHash$' .)
(cd p23/phase1bridge && go test -mod=readonly -run '^TestOfficialLogPins$' ./...)
python3 p23/native381/run.py build-verifier --out "$(mktemp -d)"
```

The cold receipts target fixed transactions and preapproved test verification keys. The full local archive is required to repeat the exact historical verifications. It contains the matching key files and original reproduction notes. With the local `spv-token-provenance.bundle` available, clone it to a scratch directory and run the ordinary receiver entry points there. The checks use prepared proofs and do not regenerate them.

```sh
git clone -b research/spv-provenance /path/to/spv-token-provenance.bundle spv-lab
test "$(git -C spv-lab rev-parse HEAD)" = 7535ed60209091fb0a4c0dcbb0a471590af5492d
cd spv-lab/projects/spv-token-provenance-lab
python3 replay_cold.py --inclusion
python3 p23/native381/replay_archived.py
python3 local_dag.py compare versions/lab-v1/local versions/lab-v1/local/request.json
```

Without the bundle, the research source, results and receipt hashes remain available for review. The exact proof replay requires the matching test VKs. The Cardano result concerns an offline signed topology, and the successor was proved with a separate experimental key. The independently funded regtest graph belongs to the BN254 measurements.
