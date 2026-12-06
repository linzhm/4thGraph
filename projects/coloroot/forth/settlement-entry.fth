REQUIRE BSV

( The executing stack includes the state pushed by the token lock. )
: cr02-settlement-code ( script -- script )
    bsv-empty op-depth op-8 op-numequalverify SWAP bsv-cat-code ;

: cr03-settlement-code ( script -- script )
    bsv-empty op-depth op-7 op-numequalverify SWAP bsv-cat-code ;
