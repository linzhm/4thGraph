\ The six-seat fixture starts preflop, with seat 3 facing a 2,000 sat blind.
\ Request: two outpoints (72), output prefix (12), state prefix (39), suffix (208).
\ Result: the complete unsigned BSV transaction. The wallet signs both inputs.
: raise-to ( total request output -- length ) { total request output -- }
    total 4000 < total 10000 > or
    request input-base < request memory-size 714 - > or or
    output request 331 + < output 65153 > or or
    if 0 exit then

    output 383 erase
    2 output c! 2 output 4 + c!
    request output 5 + 36 move
    254 output 42 + c!
    255 output 43 + c! 255 output 44 + c! 255 output 45 + c!
    request 36 + output 46 + 36 move
    255 output 83 + c! 255 output 84 + c!
    255 output 85 + c! 255 output 86 + c!
    1 output 87 + c!

    request 72 + output 88 + 51 move
    total output 139 + !
    total 2000 - output 147 + !
    10000 total - output 155 + !
    total output 163 + !
    request 123 + output 171 + 208 move
    383 ;
export raise-to
