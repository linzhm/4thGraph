\ Reference-only: authorization remains in the holder's own trust domain.
\ These declarations do not represent an actual signature or an MPC result.
: AUTHORIZE-ORDINARY ( -- flag ) HOLDERS-AUTHORIZED? ;
: AGREE-ORDINARY ( -- flag ) HOLDERS-AUTHORIZED? ;
