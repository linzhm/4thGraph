REQUIRE BSV

( The receiver and issuer use the same two parameterized Script constructors. )
: lab-p2pk ( bytes -- script )
    bsv-empty swap bsv-push op-checksig ;

: lab-state ( bytes bytes -- script )
    ( bottom to top: owner, encoded state )
    bsv-empty swap bsv-push op-drop swap bsv-push op-checksig ;
