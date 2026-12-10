REQUIRE BSV

bytes-param: ticket-prefix 42 ;
bytes-param: material-prefix 32 ;
bytes-param: material-suffix 40 ;
bytes-param: response-pubkey 33 ;
bytes-param: payout-tail 52 ;

bsv-effect: material-ticket-begin -- script ;
: material-ticket-begin
    bsv-empty op-if
        response-pubkey bsv-push op-checksig
    op-else
        ( Witness: BIP143 preimage, complete coinbase, false. )
        op-dup 42 bsv-num op-split
        op-swap ticket-prefix bsv-push op-equalverify
        5 bsv-num op-split op-nip

        ( Compare the entire output layout, including the actual duty outpoint. )
        op-2 op-pick 68 bsv-num op-split op-nip 36 bsv-num op-split op-drop
        op-dup op-toaltstack
        material-prefix bsv-push op-swap op-cat material-suffix bsv-push op-cat
        op-equalverify

        ( Require the state input followed by output 1 of this exact coinbase. )
        op-hash256 bytes-hex 01000000 bsv-push op-cat
        op-fromaltstack op-swap op-cat op-hash256
        op-over 4 bsv-num op-split op-nip 32 bsv-num op-split op-drop
        op-equalverify

        ( Lock the game payout before authenticating the preimage. )
        op-dup op-size 52 bsv-num op-sub op-split op-nip
        payout-tail bsv-push op-equalverify
;

( The builder inserts the shared BIP143 authenticator between these fragments. )
bsv-effect: material-ticket-finish -- script ;
: material-ticket-finish bsv-empty op-1 op-endif ;
