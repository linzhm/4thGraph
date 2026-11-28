( A: z*z + 1 = 0, z = re + i*im. Both residuals must be zero. )
( The component input bounds describe encoded integer witnesses, not C or R. )
range: component script-int -10 11 ;
range: residual script-int -1000 1001 ;
formula: a-real ( component component -- residual ) {: re im :}
    re re int* im im int* int- 1 int+ ;
formula: a-imag ( component component -- residual ) {: re im :}
    2 re int* im int* ;
