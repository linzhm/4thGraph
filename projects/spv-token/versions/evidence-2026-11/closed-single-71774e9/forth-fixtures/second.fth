REQUIRE ../../../../forth/token-lock.fth

( Public, test-only owner, same policy digest and quantity. )
: fixture-lock ( -- script )
    bytes-hex 03d528ecd9b696b54c907a9ed045447a79bb408ec39b68df504bb51f459bc3ffc9
    bytes-hex 6cfdd3e67ffd46fc48ecc6413311b4fe9e69dc0d2def79e1dc1a655bd68b9260
    bytes-hex 2c01000000000000 token-lock ;
