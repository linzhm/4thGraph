\ Build-time contract records for a trusted Forth host.
\ Requires the Forth Core and String word sets. Records live in data space.

1 CONSTANT 4G-U32
1 CONSTANT 4G-PUBLIC

VARIABLE 4G-RESULT-CONTRACT
VARIABLE 4G-RESULT-RECORD
VARIABLE 4G-NAME-ADDR
VARIABLE 4G-NAME-SIZE
VARIABLE 4G-PLACE-ADDR
VARIABLE 4G-PLACE-SIZE
VARIABLE 4G-PORT-TYPE
VARIABLE 4G-PORT-VISIBILITY

: 4G-ALLOCATE ( cells -- addr )
  ALIGN HERE SWAP CELLS ALLOT ;

: 4G-COPY ( addr u -- addr' u )
  DUP >R ALIGN HERE >R DUP CHARS ALLOT R@ SWAP MOVE R> R> ;

: 4G-SLOT ( addr index -- addr' ) CELLS + ;
: 4G-NAME ( record -- addr u ) DUP 1 4G-SLOT @ SWAP 2 4G-SLOT @ ;

: 4G-LIST-HAS-NAME? ( addr u record -- flag )
  BEGIN DUP WHILE
    DUP >R 4G-NAME 2OVER 2SWAP COMPARE 0= IF
      2DROP R> DROP -1 EXIT
    THEN
    R> @
  REPEAT DROP 2DROP 0 ;

\ Contract cells hold xt, input head/tail, output head/tail, role head/tail,
\ acceptance flag and split policy. The split policy defaults to atomic.
: 4G-CONTRACT ( xt -- contract )
  DUP 0= ABORT" missing execution token"
  9 4G-ALLOCATE 9 0 DO 0 OVER I 4G-SLOT ! LOOP TUCK ! ;

: 4G-APPEND ( head-index -- )
  CELLS 4G-RESULT-CONTRACT @ +
  DUP @ 0= IF
    4G-RESULT-RECORD @ OVER !
  ELSE
    DUP CELL+ @ 4G-RESULT-RECORD @ SWAP !
  THEN
  CELL+ 4G-RESULT-RECORD @ SWAP ! ;

\ Port records hold next, name address/length, type, place address/length, visibility.
: 4G-MAKE-PORT ( contract name-addr name-u type place-addr place-u visibility -- )
  4G-PORT-VISIBILITY ! 4G-PLACE-SIZE ! 4G-PLACE-ADDR ! 4G-PORT-TYPE !
  4G-NAME-SIZE ! 4G-NAME-ADDR ! 4G-RESULT-CONTRACT !
  4G-NAME-SIZE @ 0= ABORT" empty port name"
  4G-PLACE-SIZE @ 0= ABORT" empty place name"
  4G-PORT-TYPE @ 4G-U32 = 0= ABORT" unsupported port type"
  4G-PORT-VISIBILITY @ 4G-PUBLIC = 0= ABORT" unsupported visibility"
  4G-NAME-ADDR @ 4G-NAME-SIZE @ 4G-RESULT-CONTRACT @ 1 4G-SLOT @
    4G-LIST-HAS-NAME? ABORT" duplicate port name"
  4G-NAME-ADDR @ 4G-NAME-SIZE @ 4G-RESULT-CONTRACT @ 3 4G-SLOT @
    4G-LIST-HAS-NAME? ABORT" duplicate port name"
  7 4G-ALLOCATE DUP 4G-RESULT-RECORD !
  0 OVER ! DROP
  4G-NAME-ADDR @ 4G-NAME-SIZE @ 4G-COPY
  4G-RESULT-RECORD @ 2 4G-SLOT ! 4G-RESULT-RECORD @ 1 4G-SLOT !
  4G-PORT-TYPE @ 4G-RESULT-RECORD @ 3 4G-SLOT !
  4G-PLACE-ADDR @ 4G-PLACE-SIZE @ 4G-COPY
  4G-RESULT-RECORD @ 5 4G-SLOT ! 4G-RESULT-RECORD @ 4 4G-SLOT !
  4G-PORT-VISIBILITY @ 4G-RESULT-RECORD @ 6 4G-SLOT ! ;

: 4G-CONSUME ( contract name-addr name-u type place-addr place-u visibility -- contract )
  4G-MAKE-PORT 1 4G-APPEND 4G-RESULT-CONTRACT @ ;

: 4G-PRODUCE ( contract name-addr name-u type place-addr place-u visibility -- contract )
  4G-MAKE-PORT 3 4G-APPEND 4G-RESULT-CONTRACT @ ;

: 4G-ACCEPT-FLAG ( contract -- contract )
  DUP 7 4G-SLOT DUP @ 0= 0= ABORT" duplicate acceptance flag" -1 SWAP ! ;

\ This is permission to explore visible intermediate commits. Their public
\ state, authorization, waiting, and absence of automatic rollback still need
\ to be checked against the contract and the selected backend.
: 4G-ALLOW-SPLIT ( contract -- contract )
  DUP 8 4G-SLOT DUP @ 0= 0= ABORT" duplicate split policy" -1 SWAP ! ;

\ Role records hold next, name address/length.
: 4G-AUTHORIZE ( contract role-addr role-u -- contract )
  4G-NAME-SIZE ! 4G-NAME-ADDR ! 4G-RESULT-CONTRACT !
  4G-NAME-SIZE @ 0= ABORT" empty role name"
  4G-NAME-ADDR @ 4G-NAME-SIZE @ 4G-RESULT-CONTRACT @ 5 4G-SLOT @
    4G-LIST-HAS-NAME? ABORT" duplicate authorization role"
  3 4G-ALLOCATE DUP 4G-RESULT-RECORD ! 0 OVER ! DROP
  4G-NAME-ADDR @ 4G-NAME-SIZE @ 4G-COPY
  4G-RESULT-RECORD @ 2 4G-SLOT ! 4G-RESULT-RECORD @ 1 4G-SLOT !
  5 4G-APPEND 4G-RESULT-CONTRACT @ ;

\ Read-only accessors. Linked records preserve declaration order.
: 4G-CONTRACT-WORD ( contract -- xt ) @ ;
: 4G-INPUTS ( contract -- record|0 ) 1 4G-SLOT @ ;
: 4G-OUTPUTS ( contract -- record|0 ) 3 4G-SLOT @ ;
: 4G-ROLES ( contract -- record|0 ) 5 4G-SLOT @ ;
: 4G-HAS-ACCEPT-FLAG ( contract -- flag ) 7 4G-SLOT @ ;
: 4G-ALLOWS-SPLIT ( contract -- flag ) 8 4G-SLOT @ ;
: 4G-NEXT ( record -- record|0 ) @ ;
: 4G-PORT-TYPE@ ( port -- type ) 3 4G-SLOT @ ;
: 4G-PORT-PLACE ( port -- addr u ) DUP 4 4G-SLOT @ SWAP 5 4G-SLOT @ ;
: 4G-PORT-VISIBILITY@ ( port -- visibility ) 6 4G-SLOT @ ;
