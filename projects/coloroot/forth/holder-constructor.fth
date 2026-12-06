REQUIRE BSV

( Prepend a constructor-time data push to the existing Script. )
: cr-holder-prepend ( bytes script -- script )
    bsv-empty rot bsv-push swap bsv-cat-code ;

( ordered-outputs preimage der-signature -- holder tail )
: cr-holder-tail ( bytes bytes bytes -- script )
    bytes-hex 41 bytes-cat
    bsv-empty swap bsv-push
    swap bsv-push
    cr-holder-prepend ;

( points partner-parent sponsor-parent verifier-parent ordered-outputs preimage der-signature -- script )
: cr02-holder-unlock ( bytes bytes bytes bytes bytes bytes bytes -- script )
    cr-holder-tail
    cr-holder-prepend cr-holder-prepend cr-holder-prepend cr-holder-prepend ;

( points partner-parent sponsor-parent ordered-outputs preimage der-signature -- script )
: cr03-holder-unlock ( bytes bytes bytes bytes bytes bytes -- script )
    cr-holder-tail
    cr-holder-prepend cr-holder-prepend cr-holder-prepend ;
