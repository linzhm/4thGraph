REQUIRE ../../../../forth/token-lock.fth

( Public, test-only owner, policy digest, and 300 in fixed-width LE. )
: fixture-lock ( -- script )
    bytes-hex 02fe8d1eb1bcb3432b1db5833ff5f2226d9cb5e65cee430558c18ed3a3c86ce1af
    bytes-hex 6cfdd3e67ffd46fc48ecc6413311b4fe9e69dc0d2def79e1dc1a655bd68b9260
    bytes-hex 2c01000000000000 token-lock ;
