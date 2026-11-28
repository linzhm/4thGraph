REQUIRE verifier-wrapper.fth

( The linked verifier must use the declared archived VK, layout, era and
  public-input ABI. The host binds the generic compiler backend configuration. )
: verifier-lock ( bytes -- script )
    verifier-prefix bsv-groth16-verify verifier-suffix bsv-cat-code ;
