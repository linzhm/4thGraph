pragma circom 2.2.3;

include "../../groth16/circuits/sha256_bytes.circom";
include "colorroot_spend_view_context.circom";

// Reuse the same SHA compression blocks for the two supported ordered input
// vectors. The three-input message ends in block two and the four-input
// message ends in block three. Both use a conventional double SHA-256.
template PrevoutsHash() {
    signal input four_inputs;
    signal input data[144];
    signal output digest[32];
    four_inputs * (four_inputs - 1) === 0;

    component bytes[144];
    for (var i = 0; i < 144; i++) {
        bytes[i] = Unsigned(8);
        bytes[i].value <== data[i];
        if (i >= 108) (1 - four_inputs) * data[i] === 0;
    }

    var initial[8] = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                      0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
    component rounds[3];
    for (var i = 0; i < 3; i++) {
        rounds[i] = ShaCompress();
        for (var j = 0; j < 8; j++) {
            if (i == 0) rounds[i].initial[j] <== initial[j];
            else rounds[i].initial[j] <== rounds[i - 1].state[j];
        }
        for (var w = 0; w < 16; w++) {
            for (var b = 0; b < 32; b++) {
                var index = i * 64 + w * 4 + 3 - (b \ 8);
                var bit = b % 8;
                if (index < 108) {
                    rounds[i].block[w][b] <== bytes[index].bits[bit];
                } else {
                    var short_bit = 0;
                    var long_bit = 0;
                    if (index == 108) short_bit = (128 >> bit) & 1;
                    if (index >= 120 && index < 128) short_bit = ((108 * 8) >> (8 * (127 - index) + bit)) & 1;
                    if (index < 144) long_bit = bytes[index].bits[bit];
                    if (index == 144) long_bit = (128 >> bit) & 1;
                    if (index >= 184) long_bit = ((144 * 8) >> (8 * (191 - index) + bit)) & 1;
                    rounds[i].block[w][b] <== short_bit + four_inputs * (long_bit - short_bit);
                }
            }
        }
    }

    component words[8];
    component final_hash = Sha256Bytes(32);
    for (var i = 0; i < 8; i++) {
        words[i] = Unsigned(32);
        words[i].value <== rounds[1].state[i] + four_inputs * (rounds[2].state[i] - rounds[1].state[i]);
        for (var j = 0; j < 4; j++) {
            var byte = 0;
            for (var b = 0; b < 8; b++) byte += words[i].bits[(3 - j) * 8 + b] * (1 << b);
            final_hash.data[i * 4 + j] <== byte;
        }
    }
    for (var i = 0; i < 32; i++) digest[i] <== final_hash.digest[i];
}

template ColorRootSpendView() {
    // The setup helper supplies the 227-byte template for three inputs
    // followed by the four-input template's 32-byte hashSequence field.
    var fixed[259] = sameSpendPreimageTemplate();
    var policy[2] = sameSpendPolicyLimbs();
    signal input policy_hash_hi128;
    signal input policy_hash_lo128;
    signal input forkid_all_digest_hi128;
    signal input forkid_all_digest_lo128;
    signal input preimage[227];
    signal input ordered_prevouts[144];
    signal input four_inputs;

    policy_hash_hi128 === policy[0];
    policy_hash_lo128 === policy[1];

    component prevouts = PrevoutsHash();
    prevouts.four_inputs <== four_inputs;
    for (var i = 0; i < 144; i++) prevouts.data[i] <== ordered_prevouts[i];
    for (var i = 0; i < 32; i++) {
        preimage[4 + i] === prevouts.digest[i];
        preimage[36 + i] === fixed[36 + i] + four_inputs * (fixed[227 + i] - fixed[36 + i]);
    }
    for (var i = 0; i < 36; i++) {
        preimage[68 + i] === ordered_prevouts[72 + i] + four_inputs * (ordered_prevouts[108 + i] - ordered_prevouts[72 + i]);
    }
    for (var i = 0; i < 227; i++) {
        if (i < 4 || (i >= 104 && i < 187) || i >= 219) preimage[i] === fixed[i];
    }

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
                        forkid_all_digest_hi128, forkid_all_digest_lo128]} = ColorRootSpendView();
