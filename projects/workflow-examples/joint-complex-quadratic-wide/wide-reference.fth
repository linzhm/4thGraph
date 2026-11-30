\ Fixed offline double-cell reference for K = 2^40, not a Script lock.
\ Input components are signed single cells in [-K,K].  M* multiplies two
\ signed cells exactly into a double cell; the bounded expressions below fit
\ signed 128 bits.  No general bignum implementation is provided.
\ This separate source is compared against, not claimed to be, the typed
\ formula source compiled to Script.  D+, D-, and D. use the DOUBLE word set.
decimal
1099511627776 constant wide-k
variable wide-x
variable wide-y

: wide-require-host ( -- )
  1 cells 8 <> abort" wide reference requires 64-bit Forth cells" ;
wide-require-host

: wide-bounded? ( n -- flag )
  dup wide-k negate >= swap wide-k <= and ;
: wide-assign ( x y -- )
  2dup wide-bounded? swap wide-bounded? and 0=
  abort" component outside [-K,K]"
  wide-y ! wide-x ! ;

\ A(z) = z*z + K*K.
: wide-a-real ( -- d )
  wide-x @ dup m* wide-y @ dup m* d- wide-k dup m* d+ ;
: wide-a-imag ( -- d )
  wide-x @ wide-y @ m* 2dup d+ ;

\ B(z) = (z - K*i)*(z - 1) = z*z - (1+K*i)*z + K*i.
: wide-b-real ( -- d )
  wide-x @ dup m* wide-y @ dup m* d-
  wide-x @ s>d d- wide-k wide-y @ m* d+ ;
: wide-b-imag ( -- d )
  wide-x @ wide-y @ m* 2dup d+
  wide-y @ s>d d- wide-k wide-x @ m* d- wide-k s>d d+ ;

: wide-evaluate ( x y -- )
  wide-assign ." WIDE-RESIDUALS/1 "
  wide-a-real d. wide-a-imag d. wide-b-real d. wide-b-imag d. cr ;
