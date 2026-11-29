( B has roots K*i and 1; K=2^40. )
range: component script-int -1099511627776 1099511627777 ;
range: residual script-int -10000000000000000000000000 10000000000000000000000001 ;
formula: b-real ( component component -- residual ) {: re im :}
    re re int* im im int* int- re int- 1099511627776 im int* int+ ;
formula: b-imag ( component component -- residual ) {: re im :}
    2 re int* im int* 1099511627776 re int* int- im int- 1099511627776 int+ ;
