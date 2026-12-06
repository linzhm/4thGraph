REQUIRE BSV

( These predicates take authenticated integer units from the shared SPV Token
  statement. Transaction, holder and proof bindings belong to the shared path. )
range: units cell 1 10001 ;

lock: issue-units ( issued:units )
    issued 10000 = verify ;

lock: transfer-units ( debit:units credit:units )
    debit credit = verify ;

lock: split-units ( debit:units payment:units change:units )
    debit payment change + = verify ;

lock: merge-units ( left:units right:units credit:units )
    left right + credit = verify ;
