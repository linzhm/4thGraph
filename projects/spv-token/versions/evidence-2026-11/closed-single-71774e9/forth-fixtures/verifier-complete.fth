REQUIRE ../../../../forth/verifier-complete.fth

( Public archived issuance root in wire order. )
: fixture-verifier-lock ( -- script )
    bytes-hex cfa7cd82b58ccc8bf5cfad1b7097ccabb0ccb334f2ee4ce38a76e463baa7841f
    verifier-lock ;
