( Exact integer coefficients a,b,c and Gaussian-integer candidate x+iy. )
( The mathematical solution domain is selected separately by the verifier. )
range: component script-int -10 11 ;
range: coefficient script-int -1000000 1000001 ;
range: residual script-int -211000000 211000001 ;

formula: quadratic-real ( component component coefficient coefficient coefficient -- residual ) {: x y a b c :}
    x x int* y y int* int- a int* x b int* int+ c int+ ;

formula: quadratic-imag ( component component coefficient coefficient coefficient -- residual ) {: x y a b c :}
    2 x int* y int* a int* y b int* int+ ;
