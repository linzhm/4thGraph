( Comparison: 2*x + 2*y = total, represented by an exact integer residual. )
range: variable script-int -1000 1001 ;
range: parameter script-int -10000 10001 ;
range: residual script-int -14000 14001 ;
formula: b-rule ( variable variable parameter -- residual ) {: x y total :}
    2 x int* 2 y int* int+ total int- ;
