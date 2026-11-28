REQUIRE ../../../../forth/token-lock.fth

( Public, test-only mint recipient, policy digest and 300 in fixed-width LE. )
: fixture-lock ( -- script )
    bytes-hex 037a9375ad6167ad54aa74c6348cc54d344cc5dc9487d847049d5eabb0fa03c8fb
    bytes-hex 6cfdd3e67ffd46fc48ecc6413311b4fe9e69dc0d2def79e1dc1a655bd68b9260
    bytes-hex 2c01000000000000 token-lock ;
