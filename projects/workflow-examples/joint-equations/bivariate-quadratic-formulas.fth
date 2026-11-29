\ Two independently parameterized bivariate quadratic residuals.
\ x and y are independent variables, not the real/imaginary parts of one value.
range: component script-int -10 11 ;
range: coefficient script-int -1000 1001 ;
range: residual script-int -301000 301001 ;

formula: bivariate-1 ( component component coefficient coefficient coefficient coefficient -- residual ) {: x y p q r c :}
    x x int* p int* x y int* q int* int+ y y int* r int* int+ c int+ ;

formula: bivariate-2 ( component component coefficient coefficient coefficient coefficient -- residual ) {: x y p q r c :}
    x x int* p int* x y int* q int* int+ y y int* r int* int+ c int+ ;
