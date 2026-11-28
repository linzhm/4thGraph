REQUIRE ../../../../forth/verifier-wrapper.fth

( Public issuance-root txid in wire order, from the archived test policy. )
: fixture-verifier-prefix ( -- script )
    bytes-hex cfa7cd82b58ccc8bf5cfad1b7097ccabb0ccb334f2ee4ce38a76e463baa7841f
    verifier-prefix ;
: fixture-verifier-suffix ( -- script ) verifier-suffix ;
