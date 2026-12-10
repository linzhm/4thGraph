REQUIRE BSV

range: active-seats script-int 2 10 ;
range: satoshis script-int 0 2100000000000001 ;

( Inputs are the active player count, unresolved game funds W,
  and the defaulting player's uncommitted balance. )
: default-deduction ( active-seats satoshis satoshis -- satoshis )
    2dup int- check-range satoshis drop
    rot 2 cell>int int- rot int* int+
    check-range satoshis
;
