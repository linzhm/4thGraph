\ Isolated Forth construction experiment; emits the existing JSON CPN IR.
\ This is not a new parser, production input format, or consensus program.
\ Stack strings are ( c-addr u ); every string used here is a fixed safe ASCII
\ identifier.  General JSON escaping is deliberately outside this experiment.
decimal
: quote ( -- ) 34 emit ;
: string ( c-addr u -- ) quote type quote ;
: json-key ( c-addr u -- ) string [char] : emit ;

2variable place-name
: cpn-place ( c-addr u -- )
  place-name 2!
  ." {" s" name" json-key place-name 2@ string
  ." ," s" type" json-key s" cell" string
  ." ," s" metadata" json-key ." {" s" kind" json-key s" variable" string
  ." ," s" min" json-key ." -10," s" max" json-key ." 10}}" ;

2variable node-name
2variable word-name
2variable party-name
2variable source-name
2variable arc-place
: arc ( port-addr port-u place-addr place-u -- )
  arc-place 2!
  ." {" s" name" json-key string ." ," s" place" json-key arc-place 2@ string
  ." ," s" type" json-key s" cell" string ." }" ;

: transition ( node$ word$ party$ source$ -- )
  source-name 2! party-name 2! word-name 2! node-name 2!
  ." {" s" name" json-key node-name 2@ string
  ." ," s" word" json-key word-name 2@ string
  ." ," s" inputs" json-key ." [" s" re" s" z_re" arc ." ," s" im" s" z_im" arc ." ]"
  ." ," s" outputs" json-key ." []"
  ." ," s" metadata" json-key ." {" s" party" json-key party-name 2@ string
  ." ," s" source" json-key source-name 2@ string
  ." ," s" arguments" json-key ." [" s" re" string ." ," s" im" string ." ]"
  ." ," s" accept" json-key s" zero" string ." }}" ;

2variable shared-port
: endpoint ( transition$ -- )
  ." {" s" transition" json-key string ." ," s" port" json-key shared-port 2@ string ." }" ;
: sharing ( port$ -- )
  shared-port 2! ." ["
  s" a_real" endpoint ." ," s" a_imag" endpoint ." ,"
  s" b_real" endpoint ." ," s" b_imag" endpoint ." ]" ;

: complex-graph ( -- )
  ." {" s" schema_version" json-key ." 1," s" graph" json-key ." {"
  s" schema_version" json-key ." 1," s" places" json-key ." ["
  s" z_re" cpn-place ." ," s" z_im" cpn-place ." ],"
  s" transitions" json-key ." ["
  s" a_real" s" a-real" s" A" s" forth/a.fth" transition ." ,"
  s" a_imag" s" a-imag" s" A" s" forth/a.fth" transition ." ,"
  s" b_real" s" b-real" s" B" s" forth/b.fth" transition ." ,"
  s" b_imag" s" b-imag" s" B" s" forth/b.fth" transition ." ]},"
  s" must_share" json-key ." [" s" re" sharing ." ," s" im" sharing ." ]}" cr ;

complex-graph
bye
