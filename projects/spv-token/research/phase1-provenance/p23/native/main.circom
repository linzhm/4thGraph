pragma circom 2.2.3;
include "sha256_bytes.circom";  // pinned 4thGraph #148
include "policy.circom";
include "owner.circom";

function P23LE(n, octets) {
    var value = 0;
    for (var j = n - 1; j >= 0; j--) value = value * 256 + octets[j];
    return value;
}

// Parse a complete TxOut including satoshis and CompactSize. Every active
// TxOut is a literal slice of a complete, SHA256d-hashed transaction.
template P23Output(coupon, fee, slot) {
    var len = 128 - 84*fee;
    signal input raw[len];
    signal input asset[32];
    signal output sats;
    signal output qty;
    signal output rev;
    signal output key[33];
    var rule[32] = [124,199,40,15,16,134,201,32,41,213,153,225,252,243,85,230,175,4,77,100,192,94,163,232,204,60,175,97,83,247,150,17];
    var issuer[33] = [2,121,190,102,126,249,220,187,172,85,160,98,149,206,135,11,7,2,155,252,219,45,206,40,217,89,242,129,91,22,248,23,152];
    var feeOwner[33] = [3,255,249,123,213,117,94,238,164,32,69,58,20,53,82,53,211,130,246,71,47,133,104,161,139,47,5,122,20,96,41,117,86];
    var valueBytes[8];
    for (var i=0; i<8; i++) valueBytes[i] = raw[i];
    sats <== P23LE(8,valueBytes);
    component cap = Unsigned(52);
    cap.value <== 2100000000000000 - sats;
    if (coupon || fee) sats === 10000;
    if (fee) {
        raw[8] === 35;
        qty <== 0;
        rev <== 0;
    } else {
        var prefix[7] = [119,76,81,52,71,76,49];
        for (var i=0; i<7; i++) raw[i+8] === prefix[i];
        raw[15] === 2-coupon;
        for (var i=0; i<32; i++) {
            raw[16+i] === rule[i];
            raw[48+i] === asset[i];
        }
        var quantityBytes[8];
        var revisionBytes[4];
        for (var i=0; i<8; i++) quantityBytes[i] = raw[80+i];
        for (var i=0; i<4; i++) revisionBytes[i] = raw[88+i];
        qty <== P23LE(8,quantityBytes);
        rev <== P23LE(4,revisionBytes);
        if (coupon) {
            qty === 30+10*slot;
            rev === 0;
        }
        raw[92] === 117;
    }
    raw[len-35] === 33;
    for (var j=0; j<33; j++) {
        key[j] <== raw[len-34+j];
        if (coupon) raw[len-34+j] === issuer[j];
        if (fee) raw[len-34+j] === feeOwner[j];
    }
    raw[len-1] === 172;
}

template P23Anchor() {
    signal input raw[373];
    signal input asset[32];
    signal input approved[32];
    signal output id[32];
    component hash = Hash256Bytes(373);
    for (var i=0; i<373; i++) hash.data[i] <== raw[i];
    for (var i=0; i<32; i++) {
        id[i] <== hash.digest[i];
        approved[i] === hash.digest[i];
    }
    raw[0] === 2;
    for (var j=1;j<4;j++) raw[j] === 0;
    raw[4] === 1;
    // The recipient approves this anchor txid; the pre-anchor funding point
    // and the 22-byte redeeming script are private bytes in its hash.
    raw[41] === 22;
    for (var j=64;j<68;j++) raw[j] === 255;
    raw[68] === 3;
    component slots[3];
    for (var v=0;v<3;v++) {
        var fee = (v==2);
        slots[v] = P23Output(1-fee,fee,v);
        for (var j=0;j<32;j++) slots[v].asset[j] <== asset[j];
        for (var j=0;j<128-84*fee;j++) slots[v].raw[j] <== raw[69+128*v+j];
    }
    for (var j=369;j<373;j++) raw[j] === 0;
}

// The raw parent TxOut, including its CompactSize-encoded lock, comes from
// the explicit DAG wiring in P23Payment. One fee slot has 44 active bytes
// and zero padding; every token or coupon slot occupies 128 active bytes.
template P23Spend(merge, couponSlot) {
    var vins = 1+2*merge;
    var nout = 1+merge;
    var len = 252+356*merge;
    var firstOut = 6 + vins*114;
    signal input raw[len];
    signal input asset[32];
    signal input anchor[32];
    signal input parentId[vins][32];
    signal input parentOut[vins][128];
    signal input y[vins][32];
    signal output id[32];
    signal output sats[nout];
    signal output qty[nout];
    signal output rev[nout];
    signal output key[nout][33];

    component txid = Hash256Bytes(len);
    for (var j=0;j<len;j++) txid.data[j] <== raw[j];
    for (var j=0;j<32;j++) id[j] <== txid.digest[j];
    raw[0] === 2;
    for (var j=1;j<4;j++) raw[j] === 0;
    raw[4] === vins;
    raw[firstOut-1] === nout;
    for (var j=0;j<4;j++) raw[len-4+j] === 0;

    component out[nout];
    var sumOut = 0;
    for (var v=0;v<nout;v++) {
        out[v] = P23Output(0,0,v);
        for (var j=0;j<32;j++) out[v].asset[j] <== asset[j];
        for (var j=0;j<128;j++) out[v].raw[j] <== raw[firstOut+128*v+j];
        sats[v] <== out[v].sats;
        qty[v] <== out[v].qty;
        rev[v] <== out[v].rev;
        for (var j=0;j<33;j++) key[v][j] <== out[v].key[j];
        sumOut += out[v].sats;
    }
    component totalBound = Unsigned(52);
    totalBound.value <== 2100000000000000-sumOut;

    component points = Hash256Bytes(36*vins);
    component sequence = Hash256Bytes(4*vins);
    component outputs = Hash256Bytes(128*nout);
    for (var j=0;j<128*nout;j++) outputs.data[j] <== raw[firstOut+j];
    for (var v=0;v<vins;v++) {
        var p = 5+114*v;
        var spentIndex = couponSlot;
        if (merge) {
            spentIndex = 0;
            if (v==2) spentIndex = 2;
        }
        for (var j=0;j<32;j++) raw[p+j] === parentId[v][j];
        raw[p+32] === spentIndex;
        for (var j=33;j<36;j++) raw[p+j] === 0;
        for (var j=0;j<36;j++) points.data[v*36+j] <== raw[p+j];
        var prefix[7] = [73,72,48,69,2,33,0];
        for (var j=0;j<7;j++) raw[p+36+j] === prefix[j];
        raw[p+75] === 2;
        raw[p+76] === 32;
        raw[p+109] === 65;
        for (var j=0;j<4;j++) {
            raw[p+110+j] === 255;
            sequence.data[v*4+j] <== raw[p+110+j];
        }
    }

    component finalHash[vins];
    component auth[vins];
    var sumIn = 0;
    var parentQty[vins];
    var parentRev[vins];
    for (var v=0;v<vins;v++) {
        var p = 5+114*v;
        var fee = (merge && v==2);
        var prevLen = 128-84*fee;
        var lockLen = prevLen-8;
        var past[8];
        for (var j=0;j<8;j++) past[j] = parentOut[v][j];
        sumIn += P23LE(8,past);
        if (!fee) {
            var units[8];
            var revisions[4];
            for (var j=0;j<8;j++) units[j] = parentOut[v][80+j];
            for (var j=0;j<4;j++) revisions[j] = parentOut[v][88+j];
            parentQty[v] = P23LE(8,units);
            parentRev[v] = P23LE(4,revisions);
        } else {
            parentQty[v] = 0;
            parentRev[v] = 0;
            for (var j=44;j<128;j++) parentOut[v][j] === 0;
        }
        finalHash[v] = Hash256Bytes(156+lockLen);
        for (var j=0;j<4;j++) finalHash[v].data[j] <== raw[j];
        for (var j=0;j<32;j++) {
            finalHash[v].data[4+j] <== points.digest[j];
            finalHash[v].data[36+j] <== sequence.digest[j];
        }
        for (var j=0;j<36;j++) finalHash[v].data[68+j] <== raw[p+j];
        for (var j=0;j<lockLen;j++) finalHash[v].data[104+j] <== parentOut[v][8+j];
        for (var j=0;j<8;j++) finalHash[v].data[104+lockLen+j] <== parentOut[v][j];
        for (var j=0;j<4;j++) finalHash[v].data[112+lockLen+j] <== raw[p+110+j];
        for (var j=0;j<32;j++) finalHash[v].data[116+lockLen+j] <== outputs.digest[j];
        for (var j=0;j<4;j++) finalHash[v].data[148+lockLen+j] <== raw[len-4+j];
        finalHash[v].data[152+lockLen] <== raw[p+109];
        for (var j=1;j<4;j++) finalHash[v].data[152+lockLen+j] <== 0;
        auth[v] = P23Owner();
        for (var j=0;j<32;j++) {
            auth[v].digest[j] <== finalHash[v].digest[j];
            auth[v].r[j] <== raw[p+43+j];
            auth[v].s[j] <== raw[p+77+j];
            auth[v].y[j] <== y[v][j];
        }
        for (var j=0;j<33;j++) auth[v].key[j] <== parentOut[v][prevLen-34+j];
    }
    component feeBound = Unsigned(54);
    feeBound.value <== sumIn-sumOut;
    if (!merge) {
        component approved = PolicyApprovedCoupon();
        approved.slot <== raw[37];
        for (var j=0;j<32;j++) {
            approved.anchor[j] <== anchor[j];
            approved.actual[j] <== raw[5+j];
        }
        component mint = PolicyMint();
        mint.cap <== parentQty[0];
        mint.issued <== qty[0];
        mint.revision <== rev[0];
    } else {
        component transfer = PolicyTransferTwo();
        transfer.a <== parentQty[0];
        transfer.b <== parentQty[1];
        transfer.c <== qty[0];
        transfer.d <== qty[1];
        transfer.ra <== parentRev[0];
        transfer.rb <== parentRev[1];
        transfer.rc <== rev[0];
        transfer.rd <== rev[1];
    }
}

template P23Payment() {
    signal input anchor[32];
    signal input asset[32];
    signal input txid[32];
    signal input vout;
    signal input satoshis;
    signal input amount;
    signal input revision;
    signal input owner[33];
    signal input raw[1485];
    signal input sigY[5][32];
    signal input outputY[2][32];
    var approvedAsset[32] = [59,27,15,186,49,86,18,215,22,211,29,217,2,110,197,90,73,62,135,66,127,172,136,160,237,159,77,60,28,23,106,36];
    for (var j=0;j<32;j++) asset[j] === approvedAsset[j];
    component root = P23Anchor();
    for (var j=0;j<373;j++) root.raw[j] <== raw[j];
    for (var j=0;j<32;j++) {
        root.asset[j] <== asset[j];
        root.approved[j] <== anchor[j];
    }
    component mint[2];
    for (var i=0;i<2;i++) {
        mint[i] = P23Spend(0,i);
        for (var j=0;j<252;j++) mint[i].raw[j] <== raw[373+252*i+j];
        for (var j=0;j<32;j++) {
            mint[i].anchor[j] <== anchor[j];
            mint[i].asset[j] <== asset[j];
            mint[i].parentId[0][j] <== root.id[j];
            mint[i].y[0][j] <== sigY[i][j];
        }
        for (var j=0;j<128;j++) mint[i].parentOut[0][j] <== raw[69+128*i+j];
    }
    component merge = P23Spend(1,0);
    for (var j=0;j<608;j++) merge.raw[j] <== raw[877+j];
    for (var j=0;j<32;j++) {
        merge.anchor[j] <== anchor[j];
        merge.asset[j] <== asset[j];
        merge.parentId[0][j] <== mint[0].id[j];
        merge.parentId[1][j] <== mint[1].id[j];
        merge.parentId[2][j] <== root.id[j];
        for (var i=0;i<3;i++) merge.y[i][j] <== sigY[i+2][j];
    }
    for (var j=0;j<128;j++) {
        for (var i=0;i<2;i++) merge.parentOut[i][j] <== raw[373+252*i+120+j];
        if (j<44) merge.parentOut[2][j] <== raw[325+j];
        else merge.parentOut[2][j] <== 0;
    }

    signal ids[4][32];
    for (var j=0;j<32;j++) {
        ids[0][j] <== root.id[j];
        ids[1][j] <== mint[0].id[j];
        ids[2][j] <== mint[1].id[j];
        ids[3][j] <== merge.id[j];
        merge.id[j] === txid[j];
    }
    component equal[6][2];
    var index = 0;
    for (var a=0;a<4;a++) for (var b=0;b<a;b++) {
        for (var h=0;h<2;h++) {
            equal[index][h] = EqualField();
            var left[16]; var right[16];
            for (var j=0;j<16;j++) {
                left[j] = ids[a][16*h+j];
                right[j] = ids[b][16*h+j];
            }
            equal[index][h].left <== P23LE(16,left);
            equal[index][h].right <== P23LE(16,right);
        }
        equal[index][0].result * equal[index][1].result === 0;
        index++;
    }
    component validKey[2];
    for (var i=0;i<2;i++) {
        validKey[i] = P23Pubkey();
        for (var j=0;j<33;j++) validKey[i].key[j] <== merge.key[i][j];
        for (var j=0;j<32;j++) validKey[i].y[j] <== outputY[i][j];
    }
    vout*(vout-1) === 0;
    satoshis === merge.sats[0]+vout*(merge.sats[1]-merge.sats[0]);
    amount === merge.qty[0]+vout*(merge.qty[1]-merge.qty[0]);
    revision === merge.rev[0]+vout*(merge.rev[1]-merge.rev[0]);
    for (var j=0;j<33;j++) owner[j] === merge.key[0][j]+vout*(merge.key[1][j]-merge.key[0][j]);
}

component main {public [anchor,asset,txid,vout,satoshis,amount,revision,owner]} = P23Payment();
