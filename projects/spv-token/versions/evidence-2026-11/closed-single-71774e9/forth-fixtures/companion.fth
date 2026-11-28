REQUIRE ../../../../forth/companion-lock.fth

( Public test-policy hashes: serialized verifier field, insert-template data. )
: fixture-companion ( -- script )
    bytes-hex 390924c7d35932baf4ace7c449355cdbed1a48e897b925c5a420f8af18cec6f2
    bytes-hex 214680843343c8a0cabc0861a58d261cac55312a364dc3c801631ae580f5f0e2
    companion-lock ;
