REQUIRE extension.fth

( Square and consume one sparse line before any coordinate reduction. )
formula: fp6-square-mul-line ( fp fp fp fp fp fp fp fp fp -- fp fp fp fp fp fp )
    {: a b c d e f l0 l2 l3 :}
    a a int* 4 b f int* c e int* int+ 2 int* d d int* int+ int* int- let aa
    a b int* 4 c f int* d e int* int+ int* int- 2 int* let bb
    2 a c int* int* b b int* int+ 4 2 d f int* int* e e int* int+ int* int- let cc
    a d int* b c int* int+ 4 e f int* int* int- 2 int* let dd
    2 a e int* b d int* int+ int* c c int* int+ 4 f f int* int* int- let ee
    a f int* b e int* int+ c d int* int+ 2 int* let ff
    aa l0 int* 4 ee l2 int* dd l3 int* int+ int* int- int-from-bottom 0 prime int-rem
    bb l0 int* 4 ff l2 int* ee l3 int* int+ int* int- int-from-bottom 0 prime int-rem
    cc l0 int* aa l2 int* int+ 4 ff l3 int* int* int- int-from-bottom 0 prime int-rem
    dd l0 int* bb l2 int* int+ aa l3 int* int+ int-from-bottom 0 prime int-rem
    ee l0 int* cc l2 int* int+ bb l3 int* int+ int-from-bottom 0 prime int-rem
    ff l0 int* dd l2 int* int+ cc l3 int* int+ int-from-bottom 0 prime int-rem
;
