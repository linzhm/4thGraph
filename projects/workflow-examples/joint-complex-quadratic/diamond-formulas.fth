( The residual of each assertion must equal zero. )
range: component script-int -10 11 ;
range: residual script-int -1000 1001 ;
formula: a ( component component -- residual ) {: re im :} re ;
formula: b ( component component -- residual ) {: re im :} im 1 int- ;
formula: c ( component component -- residual ) {: re im :} im im int* 1 int- ;
