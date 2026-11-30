REQUIRE BSV

( Active quantities are unsigned, positive 64-bit values. Addition uses the
  unbounded ScriptNum operation, including when the sum requires 65 bits. )
range: units script-int 1 18446744073709551616 ;
range: zero-difference script-int 0 1 ;
range: coupon-slot u32 0 2 ;

( The two authorized coupon outputs may fund distinct mint transactions.
  Both txids are the raw 32-byte digest in outpoint wire order. )
lock: approved-coupon ( actual:bytes slot:coupon-slot anchor:bytes )
    slot drop
    actual 32 bytes-check-size anchor 32 bytes-check-size bytes= ;

: same-quantity ( script-int script-int -- )
    int- check-range zero-difference drop ;

: conserved ( script-int script-int script-int script-int -- )
    int+ rot rot int+ same-quantity ;

: next-revisions ( u32 u32 u32 u32 -- cell )
    ( Move the two input revisions to the top. u32 -> cell widens exactly.
      1 + 0xffffffff = 0x100000000 can never equal a u32 output revision. )
    2swap u32>cell swap u32>cell max 1+
    rot u32>cell over = verify swap u32>cell = ;

lock: mint ( cap:units issued:units revision:u32 )
    cap issued same-quantity revision u32>cell 0= ;

lock: transfer-two ( a:units b:units c:units d:units ra:u32 rb:u32 rc:u32 rd:u32 )
    a b c d conserved
    ra rb rc rd next-revisions ;

lock: transfer-one ( a:units c:units d:units ra:u32 rc:u32 rd:u32 )
    a 0 cell>int c d conserved
    ra 0 cell>u32 rc rd next-revisions ;
