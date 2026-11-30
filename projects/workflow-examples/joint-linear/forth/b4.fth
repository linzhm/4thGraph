( A different source rule: 4*x + y = total. )
range: variable script-int -1000 1001 ;
range: parameter script-int -10000 10001 ;
range: residual script-int -15000 15001 ;
formula: b-rule ( variable variable parameter -- residual ) {: x y total :}
    4 x int* y int+ total int- ;
