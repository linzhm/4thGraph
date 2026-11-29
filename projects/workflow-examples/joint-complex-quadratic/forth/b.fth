( B: z-i times z-1 = 0, z = re + i*im. Both residuals must be zero. )
( Expanded as z*z - z - i*z + i with exact integer components. )
range: component script-int -10 11 ;
range: residual script-int -1000 1001 ;
formula: b-real ( component component -- residual ) {: re im :}
    re re int* im im int* int- re int- im int+ ;
formula: b-imag ( component component -- residual ) {: re im :}
    2 re int* im int* re int- im int- 1 int+ ;
