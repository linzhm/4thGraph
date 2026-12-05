pragma circom 2.2.3;

include "../../groth16/circuits/sha256_bytes.circom";
include "demo70_merge_proof_context.circom";

template MergeProofView() {
    var fixed[227] = sameSpendPreimageTemplate();
    var policy[2] = sameSpendPolicyLimbs();
    signal input policy_hash_hi128;
    signal input policy_hash_lo128;
    signal input forkid_all_digest_hi128;
    signal input forkid_all_digest_lo128;
    signal input preimage[227];
    signal input ordered_prevouts[108];

    policy_hash_hi128 === policy[0];
    policy_hash_lo128 === policy[1];
    for (var i = 0; i < 227; i++) {
        if ((i < 4 || i >= 36) && (i < 68 || i >= 104) && (i < 187 || i >= 219)) preimage[i] === fixed[i];
    }
    component prevouts = Hash256Bytes(108);
    for (var i = 0; i < 108; i++) prevouts.data[i] <== ordered_prevouts[i];
    for (var i = 0; i < 32; i++) preimage[4 + i] === prevouts.digest[i];
    // The proof companion executes at vin 2 after the two token parents.
    for (var i = 0; i < 36; i++) preimage[68 + i] === ordered_prevouts[72 + i];

    component view = Hash256Bytes(227);
    for (var i = 0; i < 227; i++) view.data[i] <== preimage[i];
    var hi = 0;
    var lo = 0;
    for (var i = 0; i < 16; i++) {
        hi = hi * 256 + view.digest[i];
        lo = lo * 256 + view.digest[16 + i];
    }
    forkid_all_digest_hi128 === hi;
    forkid_all_digest_lo128 === lo;
}

component main {public [policy_hash_hi128, policy_hash_lo128,
                        forkid_all_digest_hi128, forkid_all_digest_lo128]} = MergeProofView();
