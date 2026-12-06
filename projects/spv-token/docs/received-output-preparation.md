# Prepare a Charter receipt after wallet acceptance

An in-process wallet host may pass `receipt_preparation=` to native or recursive admission or checkpoint renewal. Use the existing wallet verification and persist the receipt before using its exact outpoint, serialized TxOut digest and selected deployment to schedule work. The host supplies an executor and a preparation function for its approved deployment. The default CLI does not install a worker.

A verified, portable receipt under the selected approval is reusable. Restoring it still runs the existing verifier. For a native acceptance, the scheduler records one pending or completed preparation per exact output. The wallet can look up the result without submitting or waiting for work. A failed worker is visible through its future. A later admission can retry a failed preparation.

The task concerns the received output. A later payment's outputs, recipient, fee and proof are separate. A preparation result carries no verification or spendability status.

The portable receipt prover, a production executor and any restart recovery for queued worker jobs require separate host integration. The focused tests exercise real local wallet commits with an injected verifier result and an inert executor. They do not execute the prover or a spend.
