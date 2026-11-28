REQUIRE BSV

( Archived cofactor 1-to-1 verifier ABI. The proof core, cofactor preimages,
  public MSM point and transaction context are separate host-supplied fields.
  Public inputs are authenticated by the on-chain wrapper, not pushed here. )
bytes-param: proof-core 960 ;
bytes-param: cofactor-preimages 192 ;
bytes-param: public-msm-point 96 ;
bytes-param: previous-companion 1454 ;
bytes-param: parent-metadata 73 ;
bytes-param: output-state 41 ;
bytes-param: parent-quantity 8 ;
bytes-param: policy-digest 32 ;
bytes-param: ordered-prevouts 108 ;
bytes-param: verifier-preimage 192 ;
bytes-param: public-statement 212 ;
bytes-param: public-inputs 32 ;

: verifier-unlock ( -- script )
    ( Inputs are two big-endian 128-bit signals equal to SHA256d statement. )
    public-statement bytes-sha256 bytes-sha256 public-inputs bytes= verify
    bsv-empty
    proof-core cofactor-preimages bytes-cat public-msm-point bytes-cat bsv-push
    previous-companion bsv-push parent-metadata bsv-push output-state bsv-push
    parent-quantity bsv-push policy-digest bsv-push ordered-prevouts bsv-push
    verifier-preimage bsv-push ;
