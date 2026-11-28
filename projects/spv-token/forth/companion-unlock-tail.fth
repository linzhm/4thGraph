( Fixed witness fields only; no encoded reconstruction plan is supplied. )
bytes-param: checkpoint-padding 32 ;
bytes-param: verifier-head 127 ;
bytes-param: verifier-locktime 4 ;
bytes-param: parent-claim 37 ;
bytes-param: ordered-prevouts 108 ;
bytes-param: companion-preimage 192 ;

: companion-unlock-tail ( -- script )
    bsv-empty checkpoint-padding bsv-push op-drop
    verifier-head bsv-push verifier-locktime bsv-push parent-claim bsv-push
    ordered-prevouts bsv-push companion-preimage bsv-push ;
