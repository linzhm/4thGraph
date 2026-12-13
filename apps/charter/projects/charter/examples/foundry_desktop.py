"""Bring your own approved Charter adapter, Desktop approval and Testnet publisher."""

from dataclasses import dataclass, replace
from re import fullmatch

from shared.token_foundry import AdapterPin
from shared.transaction import Transaction
from testnet_desktop import match_funding, require_wallet_network


EXPLORERS = {"testnet": "https://test.whatsonchain.com/tx/", "mainnet": "https://whatsonchain.com/tx/"}


@dataclass(frozen=True)
class NetworkProfile:
    network: str
    pin: AdapterPin
    anchor: str

    def __post_init__(self):
        if self.network not in EXPLORERS or self.pin.protocol != "spv-token":
            raise ValueError("select a network and locally approved Charter profile")
        if not fullmatch("[0-9a-f]{64}", self.pin.profile_sha256):
            raise ValueError("select the locally approved Charter profile digest")
        if not fullmatch("[0-9a-f]{64}:(0|[1-9][0-9]{0,9})", self.anchor):
            raise ValueError("select the approved display anchor outpoint")
        if int(self.anchor.partition(":")[2]) > 0xFFFFFFFF:
            raise ValueError("the approved anchor output index is outside the wire range")

    @property
    def explorer(self):
        return EXPLORERS[self.network]


def construct_unsigned(network, profiles, *, desktop_read, construct):
    """Check the explicit wallet network before calling that profile's pure constructor."""
    if network not in EXPLORERS:
        raise ValueError("select BSV Testnet or Mainnet explicitly")
    config = profiles.get(network)
    if config is None:
        raise ValueError(f"no approved Charter {network} profile configured")
    if config.network != network:
        raise ValueError("configured Charter profile belongs to another network")
    testnet = profiles.get("testnet")
    if network == "mainnet" and testnet is not None and config.pin.profile_sha256 == testnet.pin.profile_sha256:
        raise ValueError("select an independently approved Mainnet profile")
    require_wallet_network(desktop_read, network)
    candidate = construct(config)
    if not isinstance(candidate, Transaction) or any(txin.script for txin in candidate.inputs):
        raise ValueError("network construction must return an unsigned candidate")
    return config, candidate


def deliver(candidate, *, config: NetworkProfile, funding_vin, receipt_vout, funding_parent_raw, desktop_read,
            approve_desktop, assemble_charter,
            verify_charter, publish_testnet):
    """Run an already approved Testnet profile using caller-supplied callbacks.

    approve_desktop sees the complete unsigned candidate and funds only the
    selected vin. assemble_charter adds the exact approved wallet witness and
    the protocol witnesses. verify_charter must check the whole assembled
    transaction under the selected profile before publication.
    """
    if config.network != "testnet":
        raise ValueError("this delivery example only authorizes Testnet")
    if any(txin.script for txin in candidate.inputs):
        raise ValueError("the delivery candidate must be unsigned")
    if not 0 <= funding_vin < len(candidate.inputs) or not 0 <= receipt_vout < len(candidate.outputs):
        raise ValueError("funding vin or receipt vout is absent from the candidate")

    funding = candidate.inputs[funding_vin]
    match_funding(desktop_read, f"{funding.txid[::-1].hex()}:{funding.vout}", funding_parent_raw)
    funding_witness = approve_desktop(candidate, funding_vin)
    if funding_witness is None:
        return {"desktop_approval": "declined", "publication": "not_run"}
    if not isinstance(funding_witness, bytes) or not funding_witness:
        raise ValueError("Desktop approval must return the exact funding witness or decline")

    raw = assemble_charter(config, candidate, funding_vin, funding_witness)
    final = Transaction.parse(raw)
    stripped = replace(final, inputs=tuple(replace(txin, script=b"") for txin in final.inputs))
    if stripped != candidate or final.inputs[funding_vin].script != funding_witness:
        raise ValueError("assembled delivery differs from the approved candidate or funding witness")
    if verify_charter(config, final, receipt_vout) is not True:
        raise ValueError("the selected Charter verifier rejected the assembled delivery")

    txid = final.txid()
    if publish_testnet(raw) != txid:
        raise ValueError("Testnet publisher did not acknowledge the exact transaction ID")
    return {
        "desktop_approval": "approved", "publication": "publisher_acknowledged",
        "txid": txid, "profile_sha256": config.pin.profile_sha256,
        "explorer_url": config.explorer + txid,
        "intended_receipt_outpoint": f"{txid}:{receipt_vout}",
        "recipient_verification": "not_verified", "inclusion": "unknown",
    }
