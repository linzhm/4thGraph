( Bounded, single-asset accounting for the 70-unit acceptance fixture. )
range: token-units script-int 0 71 ;
range: balance-difference script-int -210 211 ;

formula: balance ( token-units token-units token-units token-units token-units token-units -- balance-difference ) {: input-a input-b minted output-a output-b burned :}
    input-a input-b int+ minted int+
    output-a int- output-b int- burned int- ;
