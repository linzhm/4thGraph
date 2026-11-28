( Exact integer residual: x*x + y*y - m. A accepts when it is zero. )
range: variable script-int -1000 1001 ;
range: parameter script-int -2000000 2000001 ;
range: residual script-int -4000001 4000002 ;
formula: circle ( variable variable parameter -- residual ) {: x y m :}
    x x int* y y int* int+ m int- ;
