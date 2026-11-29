REQUIRE BSV

( Direct polynomial basis 1,v,...,v^5 with v^6 = -4. )
( The prime occupies the bottom stack slot throughout verification. )
range: fp script-int $-122e824fb83ce0ad187c94004faff3eb926186a81d14688528275ef8087be41707ba638e584e91903cebaff25b423048689c8ed12f9fd9071dcd3dc73ebff2e98a116c25667a8f8160cf8aeeaf0a437e6913e6870000082f49d00000000008a $122e824fb83ce0ad187c94004faff3eb926186a81d14688528275ef8087be41707ba638e584e91903cebaff25b423048689c8ed12f9fd9071dcd3dc73ebff2e98a116c25667a8f8160cf8aeeaf0a437e6913e6870000082f49d00000000008b ;
range: prime script-int $122e824fb83ce0ad187c94004faff3eb926186a81d14688528275ef8087be41707ba638e584e91903cebaff25b423048689c8ed12f9fd9071dcd3dc73ebff2e98a116c25667a8f8160cf8aeeaf0a437e6913e6870000082f49d00000000008b $122e824fb83ce0ad187c94004faff3eb926186a81d14688528275ef8087be41707ba638e584e91903cebaff25b423048689c8ed12f9fd9071dcd3dc73ebff2e98a116c25667a8f8160cf8aeeaf0a437e6913e6870000082f49d00000000008c ;

formula: fp6-square ( fp fp fp fp fp fp -- fp fp fp fp fp fp )
    {: a b c d e f :}
    a a int* 4 b f int* c e int* int+ 2 int* d d int* int+ int* int- int-from-bottom 0 prime int-rem
    a b int* 4 c f int* d e int* int+ int* int- 2 int* int-from-bottom 0 prime int-rem
    2 a c int* int* b b int* int+ 4 2 d f int* int* e e int* int+ int* int- int-from-bottom 0 prime int-rem
    a d int* b c int* int+ 4 e f int* int* int- 2 int* int-from-bottom 0 prime int-rem
    2 a e int* b d int* int+ int* c c int* int+ 4 f f int* int* int- int-from-bottom 0 prime int-rem
    a f int* b e int* int+ c d int* int+ 2 int* int-from-bottom 0 prime int-rem
;

formula: fp6-mul ( fp fp fp fp fp fp fp fp fp fp fp fp -- fp fp fp fp fp fp )
    {: a b c d e f g h i j k l :}
    a g int* 4 b l int* c k int* int+ d j int* int+ e i int* int+ f h int* int+ int* int- int-from-bottom 0 prime int-rem
    a h int* b g int* int+ 4 c l int* d k int* int+ e j int* int+ f i int* int+ int* int- int-from-bottom 0 prime int-rem
    a i int* b h int* int+ c g int* int+ 4 d l int* e k int* int+ f j int* int+ int* int- int-from-bottom 0 prime int-rem
    a j int* b i int* int+ c h int* int+ d g int* int+ 4 e l int* f k int* int+ int* int- int-from-bottom 0 prime int-rem
    a k int* b j int* int+ c i int* int+ d h int* int+ e g int* int+ 4 f l int* int* int- int-from-bottom 0 prime int-rem
    a l int* b k int* int+ c j int* int+ d i int* int+ e h int* int+ f g int* int+ int-from-bottom 0 prime int-rem
;

( The twist line is l0 + l2*v^2 + l3*v^3. )
formula: fp6-mul-line ( fp fp fp fp fp fp fp fp fp -- fp fp fp fp fp fp )
    {: a b c d e f l0 l2 l3 :}
    a l0 int* 4 e l2 int* d l3 int* int+ int* int- int-from-bottom 0 prime int-rem
    b l0 int* 4 f l2 int* e l3 int* int+ int* int- int-from-bottom 0 prime int-rem
    c l0 int* a l2 int* int+ 4 f l3 int* int* int- int-from-bottom 0 prime int-rem
    d l0 int* b l2 int* int+ a l3 int* int+ int-from-bottom 0 prime int-rem
    e l0 int* c l2 int* int+ b l3 int* int+ int-from-bottom 0 prime int-rem
    f l0 int* d l2 int* int+ c l3 int* int+ int-from-bottom 0 prime int-rem
;

formula: fp6-frobenius-coefficients ( fp fp fp fp fp fp fp fp fp fp fp -- fp fp fp fp fp fp )
    {: a b c d e f k1 k2 k3 k4 k5 :}
    a
    b k1 int* int-from-bottom 0 prime int-rem
    c k2 int* int-from-bottom 0 prime int-rem
    d k3 int* int-from-bottom 0 prime int-rem
    e k4 int* int-from-bottom 0 prime int-rem
    f k5 int* int-from-bottom 0 prime int-rem
;

: fp6-one ( script -- script )
    op-1 op-0 op-0 op-0 op-0 op-0
;
: fp6-save ( script -- script )
    op-toaltstack op-toaltstack op-toaltstack op-toaltstack op-toaltstack op-toaltstack
;
: fp6-restore ( script -- script )
    op-fromaltstack op-fromaltstack op-fromaltstack op-fromaltstack op-fromaltstack op-fromaltstack
;
: fp6-drop ( script -- script )
    op-2drop op-2drop op-2drop
;
: fp6-copy ( script -- script )
    bsv-empty op-5 op-pick 6 bsv-repeat-code bsv-cat-code
;
: fp6-copy-base ( script -- script )
    bsv-empty op-11 op-pick 6 bsv-repeat-code bsv-cat-code
;
: fp6-require-nonzero ( script -- script )
    op-5 op-pick op-5 op-pick op-boolor
    op-4 op-pick op-boolor op-3 op-pick op-boolor
    op-2 op-pick op-boolor op-over op-boolor op-verify
;
: fp6-require-fp3 ( script -- script )
    op-0 op-numequalverify op-drop
    op-0 op-numequalverify op-drop
    op-0 op-numequalverify op-drop
;
