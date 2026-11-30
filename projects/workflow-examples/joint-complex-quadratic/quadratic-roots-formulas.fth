( Narrow certificates for the canonical polynomial x*x-k. )
( All residuals below must equal zero; Script checks the input ranges. )
range: coefficient script-int 0 5 ;
range: endpoint script-int -3 4 ;
range: root-count script-int 0 5 ;
range: certificate-residual script-int -1000000 1000001 ;

( The two certificates must refer to the task's actual coefficient. )
formula: same-polynomial ( coefficient coefficient coefficient -- certificate-residual ) {: task ki kc :}
    ki task int- let a
    kc task int- let b
    a a int* b b int* int+ ;

( The four checked endpoints describe two distinct, non-overlapping open )
( intervals; both endpoint products are negative, proving existence. )
formula: isolate-roots ( coefficient endpoint endpoint endpoint endpoint -- certificate-residual ) {: k l1 r1 l2 r2 :}
    l1 2 int+ let left1
    r1 1 int+ let right1
    l2 1 int- let left2
    r2 2 int- let right2
    k 2 int- k 3 int- int* let admitted-k
    l1 l1 int* k int- r1 r1 int* k int- int* 2 int+ let signs1
    l2 l2 int* k int- r2 r2 int* k int- int* 2 int+ let signs2
    left1 left1 int* right1 right1 int* int+
    left2 left2 int* int+ right2 right2 int* int+
    admitted-k admitted-k int* int+
    signs1 signs1 int* int+ signs2 signs2 int* int+ ;

( The discriminant of x*x-k is zero squared minus four times negative k. )
( Requiring it to be 8 or 12 establishes two distinct real roots. )
formula: exact-root-count ( coefficient root-count -- certificate-residual ) {: k n :}
    0 0 int* 4 1 int* 0 k int- int* int- let discriminant
    discriminant 8 int- discriminant 12 int- int* let admitted-discriminant
    n 2 int- let expected-count
    admitted-discriminant admitted-discriminant int*
    expected-count expected-count int* int+ ;
