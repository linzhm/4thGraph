pragma circom 2.2.3;

include "statement_digest.circom";

// The caller authenticates the checkpoint and processed length. The suffix
// starts at a complete block boundary, and padding encodes the whole length.
template Sha256Continuation(length) {
    signal input data[length];
    signal input midstate[32];
    signal input processed;
    signal output digest[32];
    var blocks = (length + 72) \ 64;
    component byteValue[length];
    for (var i = 0; i < length; i++) {
        byteValue[i] = Unsigned(8);
        byteValue[i].value <== data[i];
    }
    component total = Unsigned(35);
    total.value <== (processed + length) * 8;
    component rounds[blocks];
    for (var i = 0; i < blocks; i++) {
        rounds[i] = ShaCompress();
        for (var j = 0; j < 8; j++) {
            if (i == 0) {
                rounds[i].initial[j] <== midstate[4*j] * (1 << 24) + midstate[4*j+1] * (1 << 16)
                                       + midstate[4*j+2] * (1 << 8) + midstate[4*j+3];
            } else rounds[i].initial[j] <== rounds[i-1].state[j];
        }
        for (var w = 0; w < 16; w++) {
            for (var b = 0; b < 32; b++) {
                var index = i*64 + w*4 + 3 - (b \ 8);
                var tailBit = 8*(blocks*64-1-index) + b%8;
                if (index < length) rounds[i].block[w][b] <== byteValue[index].bits[b%8];
                else if (index == length) rounds[i].block[w][b] <== (128 >> (b%8)) & 1;
                else if (tailBit < 35) rounds[i].block[w][b] <== total.bits[tailBit];
                else rounds[i].block[w][b] <== 0;
            }
        }
    }
    component words[8];
    for (var i = 0; i < 8; i++) {
        words[i] = Unsigned(32);
        words[i].value <== rounds[blocks-1].state[i];
        for (var j = 0; j < 4; j++) {
            var byte = 0;
            for (var b = 0; b < 8; b++) byte += words[i].bits[(3-j)*8+b] * (1 << b);
            digest[i*4+j] <== byte;
        }
    }
}
