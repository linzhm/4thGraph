pragma circom 2.2.3;

include "../../groth16/circuits/sha256_bytes.circom";
include "demo70_mint_policy.circom";

// The supported signed fixture shape has one input, a single 72-byte
// scriptSig push, a final sequence, and zero locktime. Script verifies ECDSA.
template SignedMintShape(length, outputCount) {
    signal input data[length];
    var signatureSize = signatureScriptBytes();
    var sequence = 42 + signatureSize;
    data[0] === 2;
    for (var i = 1; i < 4; i++) data[i] === 0;
    data[4] === 1;
    for (var i = 38; i < 41; i++) data[i] === 0;
    data[41] === signatureSize;
    data[42] === signatureSize - 1;
    data[sequence - 1] === 0x41;
    for (var i = 0; i < 4; i++) data[sequence + i] === 255;
    data[sequence + 4] === outputCount;
    for (var i = 1; i <= 4; i++) data[length - i] === 0;
}

template Demo70Mint() {
    var width = outputBytes();
    var firstOutput = 47 + signatureScriptBytes();
    var parentLength = firstOutput + 2 * width + 4;
    var mintLength = firstOutput + width + 4;
    var domainLength = receiptDomainLength();
    var domain[domainLength] = receiptDomain();
    var policy[2] = mintPolicyLimbs();
    var rights[2][width] = rightOutputs();
    var tokens[2][width] = tokenOutputs();
    var hashes[2][32] = tokenOutputHashes();
    var rightUnits[2] = issuanceUnits();
    var tokenUnits[2] = issuedTokenUnits();

    signal input policy_hash_hi128;
    signal input policy_hash_lo128;
    signal input receipt_hash_hi128;
    signal input receipt_hash_lo128;
    signal input parent[parentLength];
    signal input mint[mintLength];

    policy_hash_hi128 === policy[0];
    policy_hash_lo128 === policy[1];

    component parentShape = SignedMintShape(parentLength, 2);
    component mintShape = SignedMintShape(mintLength, 1);
    component parentId = Hash256Bytes(parentLength);
    component mintId = Hash256Bytes(mintLength);
    for (var i = 0; i < parentLength; i++) {
        parentShape.data[i] <== parent[i];
        parentId.data[i] <== parent[i];
    }
    for (var i = 0; i < mintLength; i++) {
        mintShape.data[i] <== mint[i];
        mintId.data[i] <== mint[i];
    }
    parent[37] === 0; // Genesis spends the anchor at vout 0.

    // Read the consumed slot from the actual mint prevout. The digest is
    // in wire order at the input, and in display order in the receipt.
    signal right <== mint[37];
    right * (right - 1) === 0;
    for (var i = 0; i < 32; i++) mint[5 + i] === parentId.digest[i];
    for (var i = 0; i < width; i++) {
        parent[firstOutput + i] === rights[0][i];
        parent[firstOutput + width + i] === rights[1][i];
        mint[firstOutput + i] === tokens[0][i] + right * (tokens[1][i] - tokens[0][i]);
    }
    signal consumed <== rightUnits[0] + right * (rightUnits[1] - rightUnits[0]);
    signal issued <== tokenUnits[0] + right * (tokenUnits[1] - tokenUnits[0]);
    consumed === issued;

    // The output commitment above matches the full serialized output,
    // so its hash can be pinned as policy data for each of the two slots.
    component receipt = Sha256Bytes(domainLength + 68);
    for (var i = 0; i < domainLength; i++) receipt.data[i] <== domain[i];
    for (var i = 0; i < 32; i++) receipt.data[domainLength + i] <== mintId.digest[31 - i];
    for (var i = 0; i < 4; i++) receipt.data[domainLength + 32 + i] <== 0; // Selected vout 0.
    for (var i = 0; i < 32; i++) {
        receipt.data[domainLength + 36 + i] <== hashes[0][i] + right * (hashes[1][i] - hashes[0][i]);
    }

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
                        receipt_hash_hi128, receipt_hash_lo128]} = Demo70Mint();
