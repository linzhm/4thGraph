# How a name becomes a verified address

[简体中文](architecture.zh-CN.md) · [Source preview](README.md)

A Lease commits to a Zone root. A reader can check a record without trusting
the server that sent it. That check answers a question about one name, record
type and chain view. Peer authentication is a separate decision.

## Writing a name

1. **Allocation.** The selected Forth policy advances a character Path and
   creates a child. For a registrable child it also fixes the exact Free output.
   OPEN spends that outpoint. A direct BID raises quote Q by at least
   `ceil(Q/16)` satoshis, reimburses the previous bidder and distributes the
   increase. SETTLE delivers a Lease with the winning Zone root.
2. **Construction and consent.** The host selects the policy and package,
   freezes the candidate and checks inputs, outputs, fees and signing material.
   4thGraph WASM constructs contract witnesses. The external wallet decides
   whether to sign funding and owner inputs. A package hash alone grants no
   permission. Nodes evaluate the actual spends.
3. **Continuity.** UPDATE changes the root, TRANSFER changes the holder and
   RENEW adds paid credits. Follow actual successor outpoints. In the direct
   regtest profile expiry is the SETTLE confirmation height plus cumulative
   credits. A child can retain a later stored expiry but loses authority when
   its parent expires or delegation ends. A new generation requires new evidence.

The fixed gate is an absolute earliest settlement height. It does not ensure
1,008 public bidding blocks after confirmation of OPEN or the last BID.
Ordinary renewal within the term has local node evidence. Strict late-payment
handling, public expiry recovery and a competitive auction after voluntary
release remain open. A resolver can reject history but cannot reverse a spend.
Historical evidence alone does not establish which settlement branch executed.

**`.yes` is the native Namespace suffix.** MOSAIC resolves names such as `orion.yes` through its built-in Namespace resolver, without consulting the public DNS root. **YES.name — Your Entry Service for Namespace names.** YES.name is the planned compatibility entry for conventional clients. It is optional; this source preview does not ship or activate it.

## Reading and connecting

| Boundary | What the receiver checks |
| --- | --- |
| YNS and Overlay | Providers carry transaction history, inclusion and coverage evidence, delegation and Zone proofs. The reader independently chooses root, rules, chain and target. It checks ancestry, current unspent Lease, parent authority, generation, expiry and the requested name and type against the committed root. |
| Local view | Count application proof bytes separately from headers and other independent chain data. A second process using the same snapshot adds no independent source. Revalidate after a view change. Missing coverage means unknown. Only a valid absence proof supports an absent record. |
| MOSAIC host | An opt-in Hosted build can verify a selected local A record and retain its evidence digest. It supplies no port, transport or peer key. This build has no live freshness check or default Launcher integration. |
| Connection | The intended next step needs an independently approved peer and transport binding. MCHP must authenticate that peer. MCAP must allow the requested operation on the same Edge. With no authorization, stop at the verified address. Public DNS bridging is optional and outside this path. |

The resolver returns no usable address if proof is missing, the generation differs
or the authority has expired. A verified address leaves the peer unauthenticated.

[Timing](https://github.com/linzhm/YNS/issues/26) ·
[Renewal](https://github.com/linzhm/YNS/issues/9) ·
[Recovery](https://github.com/linzhm/YNS/issues/16) ·
[Host verifier](https://github.com/linzhm/YNS/pull/125) ·
[Hosted integration](https://github.com/linzhm/MOSAIC/pull/385)
