REQUIRE stdlib/script-fragments.fth
REQUIRE forth/pallas.fth
REQUIRE stdlib/secp256k1-window.fth

( Packet fragment. The packet is the only initial stack item. )
: halo2-packet-entry ( script cell -- script )
    swap op-depth op-1 op-numequalverify op-size swap bsv-num op-numequalverify
;

: halo2-proof-lock ( script script cell -- script )
    rot swap halo2-packet-entry swap bsv-cat-code op-1
;

( Serialize an unsigned ScriptNum into exactly N little-endian bytes. )
: halo2-unsigned-le ( script cell -- script )
    dup 1 + rot swap bsv-num op-num2bin swap bsv-num op-split op-drop
;

( XOR two unsigned 64-bit words. Keep one zero byte for the ScriptNum sign. )
: halo2-xor64-bytes ( script -- script )
    op-9 op-num2bin op-swap op-9 op-num2bin op-xor
;

: halo2-xor64 ( script -- script ) halo2-xor64-bytes op-bin2num ;

( Rotate the XOR by a whole number of bytes. Split the eight data bytes
  little-endian, then decode with a new positive sign byte. )
: halo2-xor-ror64-bytes ( script cell -- script )
    swap halo2-xor64-bytes op-8 op-split op-drop swap bsv-num
    op-split op-swap op-cat script-le-unsigned
;

( Rotate an unsigned 64-bit word using two complementary powers of two. )
: halo2-ror64 ( script bytes bytes -- script )
    rot op-dup rot dup rot swap bsv-push op-div op-swap swap bsv-push op-mod
    swap bsv-push op-mul op-add
;

( Move the existing zero sign byte behind the rotated word. )
: halo2-xor-ror64-reuse-sign ( script cell -- script )
    swap halo2-xor64-bytes swap
    dup 8 swap - rot rot bsv-num op-split swap bsv-num op-split
    op-rot op-swap op-cat op-cat op-bin2num
;

( ROR63 = ROL1. Doubling spills the old high bit into the ninth byte. )
: halo2-rol64-one ( script -- script )
    op-dup op-add op-9 op-num2bin op-8 op-split op-bin2num
    op-swap script-le-unsigned op-add
;

( XOR three unsigned words and keep the eight output bytes. )
: halo2-xor-three-le64 ( script -- script )
    halo2-xor64-bytes op-swap op-9 op-num2bin op-xor op-8 op-split op-drop
;
