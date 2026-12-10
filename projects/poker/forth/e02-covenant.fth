REQUIRE BSV

( Fixed public-card regtest covenant. Bind only public inputs at build time. )
bytes-param: event-hash 32 ;
bytes-param: template-tail 52 ;
bytes-param: share-context 32 ;
bytes-param: cipher-r 256 ;
bytes-param: player-y 256 ;

bsv-effect: poker-unsigned script -- script ;
: poker-unsigned op-0 op-1 op-num2bin op-cat op-bin2num ;

bsv-effect: poker-reverse-step script -- script ;
: poker-reverse-step
    op-size op-0notequal op-if
        op-1 op-split op-rot op-rot op-swap op-cat op-swap
    op-endif
;

bsv-effect: poker-reverse script -- script ;
: poker-reverse
    op-0 op-swap bsv-empty poker-reverse-step 32 bsv-repeat-code bsv-cat-code op-drop
;

bsv-effect: poker-order script -- script ;
: poker-order
    bytes-hex fffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141 bsv-num-be
;

bsv-effect: poker-low-s script -- script ;
: poker-low-s
    op-hash256 poker-reverse poker-unsigned
    bytes-hex 79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798 bsv-num-be
    op-add poker-order op-mod
    op-dup bytes-hex 7fffffffffffffffffffffffffffffff5d576e7357a4501ddfe92f46681b20a0 bsv-num-be
    op-greaterthan op-if poker-order op-swap op-sub op-endif
;

( Build the public d=k=1 ECDSA check of the supplied preimage. This key
  authenticates the digest against consensus, not a player's identity. )
bsv-effect: poker-preimage-check script -- script ;
: poker-preimage-check
    poker-low-s poker-reverse
    op-size op-1 op-num2bin bytes-hex 02 bsv-push op-swap op-cat op-swap op-cat
    op-size 34 bsv-num op-add op-1 op-num2bin bytes-hex 30 bsv-push op-swap op-cat
    bytes-hex 022079be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798 bsv-push
    op-cat op-swap op-cat bytes-hex 41 bsv-push op-cat
    bytes-hex 0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798 bsv-push
    op-checksigverify
;

bsv-effect: poker-event-prefix -- script ;
: poker-event-prefix bsv-empty op-sha256 event-hash bsv-push op-equalverify ;

bsv-effect: poker-code-separator -- script ;
: poker-code-separator bsv-empty op-codeseparator ;

( The tail commits input amount and sequence, hashOutputs, locktime and type. )
bsv-effect: poker-template-guard -- script ;
: poker-template-guard
    bsv-empty op-dup op-size 52 bsv-num op-sub op-split op-nip
    template-tail bsv-push op-equalverify poker-preimage-check op-1
;

bsv-effect: poker-exp-step script cell -- script ;
: poker-exp-step { output depth }
    output op-over op-2 op-mod op-if op-2 op-pick op-mul depth bsv-num op-pick op-mod op-endif
    op-rot op-dup op-mul depth bsv-num op-pick op-mod op-rot op-2 op-div op-rot
;

bsv-effect: poker-exp script cell cell -- script ;
: poker-exp { output bits depth }
    output op-1
    bsv-empty depth 1+ poker-exp-step
    dup 256 bsv-repeat-code bits 256 / bsv-repeat-code
    swap bits 256 mod bsv-repeat-code bsv-cat-code
    bsv-cat-code op-nip op-nip
;

bsv-effect: poker-share-field script bytes cell -- script ;
: poker-share-field { output bound minimum }
    output op-5 op-pick op-size 256 bsv-num op-numequalverify poker-unsigned
    op-dup bound bsv-num-be op-lessthan op-verify op-dup minimum bsv-num op-greaterthan op-verify
;

( MODP group 14, RFC 3526. Witness items D, root, A, B and z are unsigned LE. )
bsv-effect: poker-p -- bytes ;
: poker-p bytes-hex ffffffffffffffffc90fdaa22168c234c4c6628b80dc1cd129024e088a67cc74020bbea63b139b22514a08798e3404ddef9519b3cd3a431b302b0a6df25f14374fe1356d6d51c245e485b576625e7ec6f44c42e9a637ed6b0bff5cb6f406b7edee386bfb5a899fa5ae9f24117c4b1fe649286651ece45b3dc2007cb8a163bf0598da48361c55d39a69163fa8fd24cf5f83655d23dca3ad961c62f356208552bb9ed529077096966d670c354e4abc9804f1746c08ca18217c32905e462e36ce3be39e772c180e86039b2783a2ec07a28fb5c55df06f4c52c9de2bcbf6955817183995497cea956ae515d2261898fa051015728e5a8aacaa68ffffffffffffffff ;

bsv-effect: poker-q -- bytes ;
: poker-q bytes-hex 7fffffffffffffffe487ed5110b4611a62633145c06e0e68948127044533e63a0105df531d89cd9128a5043cc71a026ef7ca8cd9e69d218d98158536f92f8a1ba7f09ab6b6a8e122f242dabb312f3f637a262174d31bf6b585ffae5b7a035bf6f71c35fdad44cfd2d74f9208be258ff324943328f6722d9ee1003e5c50b1df82cc6d241b0e2ae9cd348b1fd47e9267afc1b2ae91ee51d6cb0e3179ab1042a95dcf6a9483b84b4b36b3861aa7255e4c0278ba3604650c10be19482f23171b671df1cf3b960c074301cd93c1d17603d147dae2aef837a62964ef15e5fb4aac0b8c1ccaa4be754ab5728ae9130c4c7d02880ab9472d455655347fffffffffffffff ;

bsv-effect: poker-q-plus-one -- bytes ;
: poker-q-plus-one bytes-hex 7fffffffffffffffe487ed5110b4611a62633145c06e0e68948127044533e63a0105df531d89cd9128a5043cc71a026ef7ca8cd9e69d218d98158536f92f8a1ba7f09ab6b6a8e122f242dabb312f3f637a262174d31bf6b585ffae5b7a035bf6f71c35fdad44cfd2d74f9208be258ff324943328f6722d9ee1003e5c50b1df82cc6d241b0e2ae9cd348b1fd47e9267afc1b2ae91ee51d6cb0e3179ab1042a95dcf6a9483b84b4b36b3861aa7255e4c0278ba3604650c10be19482f23171b671df1cf3b960c074301cd93c1d17603d147dae2aef837a62964ef15e5fb4aac0b8c1ccaa4be754ab5728ae9130c4c7d02880ab9472d455655348000000000000000 ;

bsv-effect: poker-share-check -- script ;
: poker-share-check
    bsv-empty poker-p bsv-num-be
    poker-p 1 poker-share-field poker-q-plus-one 0 poker-share-field
    poker-p 1 poker-share-field poker-p 1 poker-share-field poker-q 0 poker-share-field

    ( Verify the canonical square root, then hash context and D, A, B. )
    op-3 op-pick op-dup op-mul op-6 op-pick op-mod op-5 op-pick op-numequalverify
    share-context bsv-push
    op-11 op-pick op-cat op-9 op-pick op-cat op-8 op-pick op-cat op-sha256 poker-unsigned

    ( G^z = A Y^e and R^z = B D^e modulo p. )
    op-2 op-2 op-pick 2047 8 poker-exp
    player-y bsv-num-be op-2 op-pick 256 9 poker-exp
    op-5 op-pick op-mul op-8 op-pick op-mod op-numequalverify
    cipher-r bsv-num-be op-2 op-pick 2047 8 poker-exp
    op-6 op-pick op-2 op-pick 256 9 poker-exp
    op-4 op-pick op-mul op-8 op-pick op-mod op-numequalverify
    bsv-empty op-drop 12 bsv-repeat-code bsv-cat-code
;
