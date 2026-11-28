\ Two quadratic equations read the same x and y places; each has its own
\ coefficients p,q,r,c for p*x^2 + q*x*y + r*y^2 + c = 0.
\ These graph-construction words execute at compile time.
: x-place ( -- bytes ) bytes-hex 78 ;
: y-place ( -- bytes ) bytes-hex 79 ;
: p1-place ( -- bytes ) bytes-hex 7031 ;
: q1-place ( -- bytes ) bytes-hex 7131 ;
: r1-place ( -- bytes ) bytes-hex 7231 ;
: c1-place ( -- bytes ) bytes-hex 6331 ;
: p2-place ( -- bytes ) bytes-hex 7032 ;
: q2-place ( -- bytes ) bytes-hex 7132 ;
: r2-place ( -- bytes ) bytes-hex 7232 ;
: c2-place ( -- bytes ) bytes-hex 6332 ;
: x-port ( -- bytes ) bytes-hex 78 ;
: y-port ( -- bytes ) bytes-hex 79 ;
: eq1 ( -- bytes ) bytes-hex 657131 ;
: eq2 ( -- bytes ) bytes-hex 657132 ;
: rule1 ( -- bytes ) bytes-hex 6269766172696174652d31 ;
: rule2 ( -- bytes ) bytes-hex 6269766172696174652d32 ;
: party ( -- bytes ) bytes-hex 41 ;
: source ( -- bytes ) bytes-hex 6269766172696174652d7175616472617469632d666f726d756c61732e667468 ;

: cpn-graph ( -- )
    x-place -10 10 cpn-place
    y-place -10 10 cpn-place
    p1-place -1000 1000 cpn-place
    q1-place -1000 1000 cpn-place
    r1-place -1000 1000 cpn-place
    c1-place -1000 1000 cpn-place
    p2-place -1000 1000 cpn-place
    q2-place -1000 1000 cpn-place
    r2-place -1000 1000 cpn-place
    c2-place -1000 1000 cpn-place

    eq1 rule1 party source transition
    x-port x-place arc  y-port y-place arc
    p1-place p1-place arc  q1-place q1-place arc
    r1-place r1-place arc  c1-place c1-place arc

    eq2 rule2 party source transition
    x-port x-place arc  y-port y-place arc
    p2-place p2-place arc  q2-place q2-place arc
    r2-place r2-place arc  c2-place c2-place arc

    x-port x-place sharing
    y-port y-place sharing ;
