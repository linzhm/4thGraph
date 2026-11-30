pragma circom 2.2.3;

include "circom-ecdsa/circuits/ecdsa.circom";

// SEC, DER integers and ForkID digest all use big-endian unsigned bytes;
// the imported arithmetic uses four little-endian 64-bit limbs.
template P23Words() {
    signal input data[32];
    signal output limb[4];
    component bytes[32];
    for (var i = 0; i < 32; i++) {
        bytes[i] = Num2Bits(8);
        bytes[i].in <== data[i];
    }
    for (var k = 0; k < 4; k++) {
        var w = 0;
        for (var j = 0; j < 8; j++) w += data[31-8*k-j] * (1 << (8*j));
        limb[k] <== w;
    }
}

// The affine curve equation excludes infinity. secp256k1 has cofactor one.
template P23Pubkey() {
    signal input key[33];
    signal input y[32];
    signal output point[2][4];
    component xword = P23Words();
    component yword = P23Words();
    for (var i=0; i<32; i++) {
        xword.data[i] <== key[i+1];
        yword.data[i] <== y[i];
    }
    component parity = Num2Bits(8);
    parity.in <== y[31];
    key[0] === 2 + parity.out[0];
    component xc = CheckInRangeSecp256k1();
    component yc = CheckInRangeSecp256k1();
    component curve = Secp256k1PointOnCurve();
    for (var j=0; j<4; j++) {
        point[0][j] <== xword.limb[j];
        point[1][j] <== yword.limb[j];
        xc.in[j] <== point[0][j];
        yc.in[j] <== point[1][j];
        curve.x[j] <== point[0][j];
        curve.y[j] <== point[1][j];
    }
}

// Sum two finite points for an ECDSA check. A zero first coefficient means
// its safe placeholder must be discarded. Equal points double; a vertical
// line would give infinity and is rejected. The unused unequal-add gadget
// receives G and 2G, which are distinct finite points.
template P23FinalSum() {
    signal input a[2][4];
    signal input b[2][4];
    signal input skipA;
    signal output x[4];
    component equalX = BigIsEqual(4);
    component equalY = BigIsEqual(4);
    for (var j=0; j<4; j++) {
        equalX.in[0][j] <== a[0][j];
        equalX.in[1][j] <== b[0][j];
        equalY.in[0][j] <== a[1][j];
        equalY.in[1][j] <== b[1][j];
    }
    signal doDouble <== (1-skipA) * equalX.out;
    signal doAdd <== (1-skipA) - doDouble;
    doDouble * (1-equalY.out) === 0;

    var G[2][4] = [[6481385041966929816,188021827762530521,6170039885052185351,8772561819708210092],
                   [11261198710074299576,18237243440184513561,6747795201694173352,5204712524664259685]];
    var twoG[2][4] = [[12370272968204394213,6662950628856118439,3478257130916576472,14268669794154544493],
                      [2550217892273579306,17867523981857706209,11800983642684844782,1936944757666071353]];
    component add = Secp256k1AddUnequal(64,4);
    component dbl = Secp256k1Double(64,4);
    for (var i=0; i<2; i++) {
        for (var j=0; j<4; j++) {
            add.a[i][j] <== G[i][j] + doAdd*(a[i][j]-G[i][j]);
            add.b[i][j] <== twoG[i][j] + doAdd*(b[i][j]-twoG[i][j]);
            dbl.in[i][j] <== a[i][j];
        }
    }
    signal normal[4];
    for (var j=0; j<4; j++) {
        normal[j] <== add.out[0][j] + doDouble*(dbl.out[0][j]-add.out[0][j]);
        x[j] <== normal[j] + skipA*(b[0][j]-normal[j]);
    }
}

template P23Owner() {
    signal input digest[32];
    signal input key[33];
    signal input y[32];
    signal input r[32];
    signal input s[32];

    component pk = P23Pubkey();
    component msg = P23Words();
    component R = P23Words();
    component S = P23Words();
    for (var i=0; i<32; i++) {
        msg.data[i] <== digest[i];
        R.data[i] <== r[i];
        S.data[i] <== s[i];
        pk.y[i] <== y[i];
    }
    for (var i=0; i<33; i++) pk.key[i] <== key[i];

    // Canonical signed DER integers in the fixed 71-byte profile. The caller
    // constrains the raw pushes, sequence tags, 00 before R, lengths and 41.
    component rHead=Num2Bits(8);
    component sHead=Num2Bits(8);
    component sNext=Num2Bits(8);
    component sLeadingZero=IsZero();
    rHead.in <== r[0]; sHead.in <== s[0]; sNext.in <== s[1];
    sLeadingZero.in <== s[0];
    rHead.out[7] === 1;
    sHead.out[7] === 0;
    sLeadingZero.out*(1-sNext.out[7]) === 0;
    var order[100] = get_secp256k1_order(64,4);
    var halfPlusOne[4] = [16134479119472337057,6725966010171805725,18446744073709551615,9223372036854775807];
    component validR=BigLessThan(64,4);
    component lowS=BigLessThan(64,4);
    component inv=BigModInv(64,4);
    for (var j=0; j<4; j++) {
        validR.a[j] <== R.limb[j]; validR.b[j] <== order[j];
        lowS.a[j] <== S.limb[j]; lowS.b[j] <== halfPlusOne[j];
        inv.in[j] <== S.limb[j]; inv.p[j] <== order[j];
    }
    validR.out === 1; lowS.out === 1;

    component u=BigMultModP(64,4);
    component v=BigMultModP(64,4);
    for (var j=0; j<4; j++) {
        u.a[j] <== msg.limb[j]; u.b[j] <== inv.out[j]; u.p[j] <== order[j];
        v.a[j] <== R.limb[j]; v.b[j] <== inv.out[j]; v.p[j] <== order[j];
    }
    component zeroU=BigIsEqual(4);
    for (var j=0; j<4; j++) {
        zeroU.in[0][j] <== u.out[j]; zeroU.in[1][j] <== 0;
    }
    // The imported multiplier unconditionally instantiates an affine add for
    // each candidate bit. For n-1 its final zero bit would still instantiate
    // (-Q)+Q. Use the exact identity (n-1)Q = 1*(-Q) for this coefficient.
    var fp[100] = get_secp256k1_prime(64,4);
    component minusOne=BigIsEqual(4);
    component negateY=BigSub(64,4);
    for (var j=0; j<4; j++) {
        minusOne.in[0][j] <== v.out[j]; minusOne.in[1][j] <== order[j]-(j==0);
        negateY.a[j] <== fp[j]; negateY.b[j] <== pk.point[1][j];
    }
    negateY.underflow === 0;
    component fixedMul=ECDSAPrivToPub(64,4);
    component pointMul=Secp256k1ScalarMult(64,4);
    for (var j=0; j<4; j++) {
        fixedMul.privkey[j] <== u.out[j] + ((j==0) ? zeroU.out : 0);
        pointMul.scalar[j] <== v.out[j] + minusOne.out*((j==0)-v.out[j]);
        pointMul.point[0][j] <== pk.point[0][j];
        pointMul.point[1][j] <== pk.point[1][j] + minusOne.out*(negateY.out[j]-pk.point[1][j]);
    }
    component sum=P23FinalSum();
    sum.skipA <== zeroU.out;
    for (var i=0; i<2; i++) for (var j=0; j<4; j++) {
        sum.a[i][j] <== fixedMul.pubkey[i][j];
        sum.b[i][j] <== pointMul.out[i][j];
    }

    component reduced=BigMod(64,4);
    for (var j=0; j<4; j++) {
        reduced.a[j] <== sum.x[j]; reduced.a[j+4] <== 0;
        reduced.b[j] <== order[j];
    }
    for (var j=0; j<4; j++) reduced.mod[j] === R.limb[j];
}
