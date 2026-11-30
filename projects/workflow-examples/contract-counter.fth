( Standard Forth computation and a proposed 4thGraph contract description. )
( The 4G- words are supplied by the contract build environment. )

DECIMAL

: ADVANCE? ( u -- next flag )
  DUP 100 U< IF
    1+ 0 0=
  ELSE
    0
  THEN ;

: COUNTER ( -- contract )
  ['] ADVANCE? 4G-CONTRACT
  S" current" 4G-U32 S" counter-state" 4G-PUBLIC 4G-CONSUME
  S" next"    4G-U32 S" counter-state" 4G-PUBLIC 4G-PRODUCE
  4G-ACCEPT-FLAG
  S" holder" 4G-AUTHORIZE ;
