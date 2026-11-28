REQUIRE BSV

( Archived 1-to-1 holder input: caller supplies the signed 0x41 signature,
  actual companion funding transaction, ordered prevouts and this input's
  preimage. The host signs; this build word serializes the four witness fields. )
bytes-param: holder-signature 71 ;
bytes-param: companion-transaction 1454 ;
bytes-param: ordered-prevouts 108 ;
bytes-param: holder-preimage 944 ;

: holder-unlock ( -- script )
    bsv-empty
    holder-signature bsv-push
    companion-transaction bsv-push
    ordered-prevouts bsv-push
    holder-preimage bsv-push ;
