REQUIRE BSV

( These predicates check integer token units and ordered input outpoints.
  Callers resolve the actual transaction inputs before applying the policy. )
range: units cell 1 10001 ;

lock: issue-units ( issued:units )
    issued 10000 = verify ;

( The approved anchor is vin 0. The selected ordinary sponsor is vin 1. )
lock: issue-input-order ( actual:bytes anchor:bytes sponsor:bytes )
    actual 72 bytes-check-size
    anchor 36 bytes-check-size sponsor 36 bytes-check-size bytes-cat bytes= verify ;

lock: transfer-units ( debit:units credit:units )
    debit credit = verify ;

lock: split-units ( debit:units payment:units change:units )
    debit payment change + = verify ;

lock: merge-units ( left:units right:units credit:units )
    left right + credit = verify ;
