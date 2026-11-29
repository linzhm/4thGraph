( A: z*z + K*K = 0; K=2^40. Script-int products remain exact. )
range: component script-int -1099511627776 1099511627777 ;
range: residual script-int -10000000000000000000000000 10000000000000000000000001 ;
formula: a-real ( component component -- residual ) {: re im :}
    re re int* im im int* int- 1099511627776 1099511627776 int* int+ ;
formula: a-imag ( component component -- residual ) {: re im :}
    2 re int* im int* ;
