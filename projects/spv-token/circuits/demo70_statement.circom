pragma circom 2.2.3;

include "../../groth16/circuits/sha256_bytes.circom";
include "demo70_context.circom";

template Demo70Statement() {
    var rows = receiptCount();
    var width = receiptWidth();
    var payloads[rows][width] = receiptPayloads();
    var amounts[rows][8] = lifecycleAmounts();
    var policy[2] = policyLimbs();

    signal input policy_hash_hi128;
    signal input policy_hash_lo128;
    signal input receipt_hash_hi128;
    signal input receipt_hash_lo128;
    signal input selected[rows];

    policy_hash_hi128 === policy[0];
    policy_hash_lo128 === policy[1];

    // A witness selects one actual output and its transition in the pinned
    // deterministic fixture. Both the opening and quantities use that row.
    var count = 0;
    for (var i = 0; i < rows; i++) {
        selected[i] * (selected[i] - 1) === 0;
        count += selected[i];
    }
    count === 1;

    // Ordered columns: token in, consumed right, token out, burned,
    // issued rights A/B, genesis flag and mint flag.
    signal totals[8];
    for (var column = 0; column < 8; column++) {
        var total = 0;
        for (var i = 0; i < rows; i++) {
            total += selected[i] * amounts[i][column];
        }
        totals[column] <== total;
    }
    totals[0] + totals[1] === totals[2] + totals[3];
    totals[4] === 30 * totals[6];
    totals[5] === 40 * totals[6];
    totals[1] * (1 - totals[7]) === 0;
    (totals[1] - 30 * totals[7]) * (totals[1] - 40 * totals[7]) === 0;

    component receipt = Sha256Bytes(width);
    for (var j = 0; j < width; j++) {
        var byte = 0;
        for (var i = 0; i < rows; i++) {
            byte += selected[i] * payloads[i][j];
        }
        receipt.data[j] <== byte;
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
                        receipt_hash_hi128, receipt_hash_lo128]} = Demo70Statement();
