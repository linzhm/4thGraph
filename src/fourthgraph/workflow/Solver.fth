\ Bounded rational linear solver, run OFF CHAIN by an ANS Forth host.
\ Input: ( solver-rows a0 b0 constant0 a1 b1 constant1 -- ).  Rows use
\ a*x+b*y+constant=0; unused row 1 is padded with zeros.
\ Output: SOLVER1 1 solver-rows kind den nx ny dx dy nops [solver-rows...] [ops...]
\ or:     SOLVER1 0 reason
\ Rows are triples (a b rhs), operations quadruples (tag target source factor).
\ Kinds: 1 unique, 2 empty, 3 affine. Tags: 1 swap, 3 add.
\ Unsupported reasons: 1 cell width, 2 row count, 3 input bound,
\ 4 add factor, 5 intermediate bound, 6 operation limit,
\ 7 rank zero (two-dimensional affine space), 8 claim bound.
\ ANS Forth core and core-extension words (including ?DO, 0<>, TRUE,
\ FALSE, <= and >=); no host callback computes any mathematical result.

create matrix 6 cells allot
create steps 128 cells allot
create solver-scratch 3 cells allot
variable solver-rows
variable nsteps
variable reason
variable pivot
variable factor
variable tmp
variable kind
variable den
variable nx
variable ny
variable dx
variable dy
variable det
variable divisor
variable selected

: m@ ( row column -- value ) swap 3 * + cells matrix + @ ;
: m! ( value row column -- ) swap 3 * + cells matrix + ! ;
: s@ ( column -- value ) cells solver-scratch + @ ;
: s! ( value column -- ) cells solver-scratch + ! ;
: within-bound ( n -- flag ) dup -1000000 >= swap 1000000 <= and ;
: gcd-positive ( a b -- gcd ) abs swap abs swap begin dup while tuck mod repeat drop ;

: record-step ( tag target source factor -- )
  nsteps @ 4 * cells steps + >r
  r@ 3 cells + ! r@ 2 cells + ! r@ cell+ ! r> !
  1 nsteps +! ;

: swap-rows ( -- )
  nsteps @ 32 >= if 6 reason ! exit then
  3 0 do
    0 i m@ tmp !  1 i m@ 0 i m!  tmp @ 1 i m!
  loop
  1 0 1 0 record-step ;

: add-row ( -- )
  nsteps @ 32 >= if 6 reason ! exit then
  factor @ -1000 < factor @ 1000 > or if 4 reason ! exit then
  3 0 do
    1 i m@ factor @ 0 i m@ * + dup within-bound 0= if
      drop 5 reason ! unloop exit
    then i s!
  loop
  3 0 do i s@ 1 i m! loop
  3 1 0 factor @ record-step ;

: eliminate ( -- )
  solver-rows @ 2 <> if exit then
  0 0 m@ 1 0 m@ or 0<> if 0 else 1 then pivot !
  0 pivot @ m@ 0= if
    1 pivot @ m@ 0= if exit then
    swap-rows
  then
  begin reason @ 0= 1 pivot @ m@ 0<> and while
    1 pivot @ m@ 0 pivot @ m@ / negate factor !
    factor @ 0= if swap-rows else add-row then
  repeat ;

: normalize-point ( -- )
  den @ 0< if den @ negate den ! nx @ negate nx ! ny @ negate ny ! then
  nx @ ny @ gcd-positive den @ gcd-positive divisor !
  nx @ divisor @ / nx ! ny @ divisor @ / ny ! den @ divisor @ / den ! ;

: find-contradiction ( -- flag )
  solver-rows @ 0 do
    i 0 m@ 0= i 1 m@ 0= and i 2 m@ 0<> and if
      true unloop exit
    then
  loop false ;

: make-unique ( -- )
  1 kind !
  det @ den !
  0 2 m@ 1 1 m@ * 0 1 m@ 1 2 m@ * - nx !
  0 0 m@ 1 2 m@ * 0 2 m@ 1 0 m@ * - ny !
  normalize-point ;

: make-affine ( -- )
  -1 selected !
  solver-rows @ 0 do
    i 0 m@ i 1 m@ or 0<> if i selected ! leave then
  loop
  selected @ -1 = if 7 reason ! exit then
  3 kind !
  selected @ 1 m@ negate dx ! selected @ 0 m@ dy !
  selected @ 0 m@ 0<> if
    selected @ 0 m@ den ! selected @ 2 m@ nx !
  else
    selected @ 1 m@ den ! selected @ 2 m@ ny !
  then
  normalize-point ;

: classify ( -- )
  find-contradiction if 2 kind ! exit then
  solver-rows @ 2 = if
    0 0 m@ 1 1 m@ * 0 1 m@ 1 0 m@ * - det !
    det @ 0<> if make-unique exit then
  then
  make-affine ;

: validate-claim ( -- )
  den @ within-bound nx @ within-bound and ny @ within-bound and
  dx @ within-bound and dy @ within-bound and 0= if 8 reason ! then ;

: emit-result ( -- )
  ." SOLVER1 "
  reason @ if 0 . reason @ . cr exit then
  1 . solver-rows @ . kind @ . den @ . nx @ . ny @ . dx @ . dy @ . nsteps @ .
  solver-rows @ 0 do 3 0 do j i m@ . loop loop
  nsteps @ 4 * 0 ?do i cells steps + @ . loop
  cr ;

: solve ( solver-rows a0 b0 constant0 a1 b1 constant1 -- )
  1 2 m! 1 1 m! 1 0 m! 0 2 m! 0 1 m! 0 0 m! solver-rows !
  0 nsteps ! 0 reason ! 0 kind ! 1 den ! 0 nx ! 0 ny ! 0 dx ! 0 dy !
  1 cells 8 <> if 1 reason ! emit-result exit then
  solver-rows @ 1 < solver-rows @ 2 > or if 2 reason ! emit-result exit then
  solver-rows @ 0 do
    3 0 do j i m@ within-bound 0= if 3 reason ! then loop
  loop
  reason @ if emit-result exit then
  solver-rows @ 0 do i 2 m@ negate i 2 m! loop
  eliminate
  reason @ 0= if classify then
  reason @ 0= if validate-claim then
  emit-result ;
