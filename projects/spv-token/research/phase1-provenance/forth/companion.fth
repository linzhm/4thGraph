REQUIRE BSV

bytes-param: projection-digest 32 ;
bytes-param: fixture-signer 33 ;

( The caller opens the digest in the consumed parent lock. The signature
  policy and projection serializer are checked by the recipient adapter. )
: open-projection ( bytes -- )
    OP_SHA256 projection-digest OP_EQUALVERIFY ;

: companion ( bytes bytes -- cell )
    open-projection fixture-signer OP_CHECKSIG ;
