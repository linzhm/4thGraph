( Experimental three-stage public u32 contract; intermediate commits are allowed. )
REQUIRE stdlib/contract.fth
DECIMAL

: ADD-ONE ( u -- u )
  1+ DUP 4294967296 = IF DROP 0 THEN ;
: SCALE ( u -- u )
  DUP + DUP 4294967296 U< 0= IF 4294967296 - THEN ;
: ACCEPT-STATE ( u -- u flag ) 0 0= ;
: RUN ( u -- u flag ) ADD-ONE SCALE ACCEPT-STATE ;

: CONTRACT ( -- contract )
  ['] RUN 4G-CONTRACT
  S" current" 4G-U32 S" counter-state" 4G-PUBLIC 4G-CONSUME
  S" next" 4G-U32 S" counter-state" 4G-PUBLIC 4G-PRODUCE
  4G-ACCEPT-FLAG
  S" holder" 4G-AUTHORIZE
  4G-ALLOW-SPLIT ;
