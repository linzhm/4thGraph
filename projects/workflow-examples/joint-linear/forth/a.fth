( A: x + y = total, represented by an exact integer residual. )
range: variable script-int -1000 1001 ;
range: parameter script-int -10000 10001 ;
range: residual script-int -13000 13001 ;
formula: a-rule ( variable variable parameter -- residual ) {: x y total :}
    x y int+ total int- ;
