pragma circom 2.2.3;

include "../../groth16/circuits/sha256_bytes.circom";
include "demo70_transfer_policy.circom";

template Demo70Transfer() {
    var signerWidths[2] = transferSignatureWidths();
    var prevoutSlots[2] = transferPrevoutSlots();
    var width = transferOutputWidth();
    var firstOutput = 6 + 2 * 41 + signerWidths[0] + signerWidths[1];
    var length = firstOutput + 2 * width + 4;
    var domainLength = transferDomainLength();
    var domain[domainLength] = transferReceiptDomain();
    var policy[2] = transferPolicyLimbs();
    var outputs[2][width] = transferOutputs();
    var outputHash[32] = transferSelectedOutputHash();
    var units[3] = transferUnits();

    signal input policy_hash_hi128;
    signal input policy_hash_lo128;
    signal input receipt_hash_hi128;
    signal input receipt_hash_lo128;
    signal input payment[length];

    policy_hash_hi128 === policy[0];
    policy_hash_lo128 === policy[1];
    payment[0] === 2;
    for (var j = 1; j < 4; j++) payment[j] === 0;
    payment[4] === 2;

    // One token input followed by an ordinary BSV fee input. This hashes
    // the actual prevout IDs, unlocking scripts and outputs together.
    var inputStart = 5;
    for (var i = 0; i < 2; i++) {
        payment[inputStart + 32] === prevoutSlots[i];
        for (var j = 33; j < 36; j++) payment[inputStart + j] === 0;
        payment[inputStart + 36] === signerWidths[i];
        payment[inputStart + 37] === signerWidths[i] - 1;
        payment[inputStart + 36 + signerWidths[i]] === 0x41;
        for (var j = 0; j < 4; j++) payment[inputStart + 37 + signerWidths[i] + j] === 255;
        inputStart += 41 + signerWidths[i];
    }
    payment[firstOutput - 1] === 2;
    for (var i = 0; i < 2; i++) {
        for (var j = 0; j < width; j++) payment[firstOutput + i * width + j] === outputs[i][j];
    }
    for (var i = 1; i <= 4; i++) payment[length - i] === 0;
    // Recipient validation authenticates the consumed token role and
    // units against the actual parent and its separate credential.
    units[0] === units[1] + units[2];

    component txid = Hash256Bytes(length);
    for (var i = 0; i < length; i++) txid.data[i] <== payment[i];

    component receipt = Sha256Bytes(domainLength + 68);
    for (var i = 0; i < domainLength; i++) receipt.data[i] <== domain[i];
    for (var i = 0; i < 32; i++) receipt.data[domainLength + i] <== txid.digest[31 - i];
    for (var i = 0; i < 4; i++) receipt.data[domainLength + 32 + i] <== 0;
    for (var i = 0; i < 32; i++) receipt.data[domainLength + 36 + i] <== outputHash[i];
    var hi = 0;
    var lo = 0;
    for (var i = 0; i < 16; i++) {
        hi = hi * 256 + receipt.digest[i];
        lo = lo * 256 + receipt.digest[i + 16];
    }
    receipt_hash_hi128 === hi;
    receipt_hash_lo128 === lo;
}

component main {public [policy_hash_hi128, policy_hash_lo128,
                        receipt_hash_hi128, receipt_hash_lo128]} = Demo70Transfer();
