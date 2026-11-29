( Exact integer residual: x - y - k. C accepts when it is zero. )
range: variable script-int -1000 1001 ;
range: parameter script-int -2000000 2000001 ;
range: residual script-int -4000001 4000002 ;
formula: difference ( variable variable parameter -- residual ) {: x y k :}
    x y int- k int- ;
