"""Host side of the project contract ABI. Manifest approvals are supplied by the local caller."""

from binascii import unhexlify
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from fourthgraph.bsv.artifacts import script_listing
from fourthgraph.bsv.script import without_codeseparators
from fourthgraph.bsv.spend_authorization import prepare_authorization
from fourthgraph.bsv.transaction import CHRONICLE, SIGHASH_SINGLE, SIGHASH_TYPES, Input, hash256, preimage_forkid, preimage_otda


ABI = "4thgraph.project-contract"
MAX_ABI_BYTES = 8 * 1024 * 1024
SETTLEMENT_FIELDS = ("version", "outpoint", "sequence", "outputs", "locktime")
REQUIRED_METHODS = ("recognize", "prepare_spend", "build_script_sig")
OPTIONAL_METHODS = ("build_script_pubkey",)


class ContractError(ValueError):
    def __init__(self, status, detail):
        self.status = status
        super().__init__(detail)


def wire_tx(tx):
    return {"version": tx.version, "locktime": tx.locktime,
            "inputs": [{"outpoint": i.outpoint().hex(), "script": i.script.hex(), "sequence": i.sequence} for i in tx.inputs],
            "outputs": [{"lock": o.script.hex(), "amount": o.value} for o in tx.outputs]}


def checked_file(root, entry):
    path = (root / entry["file"]).resolve()
    if not path.is_relative_to(root) or sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
        raise ContractError("UnapprovedArtifact", "file outside package or digest mismatch")
    return path


def validated_template_slots(parameters, script_size):
    """Return approved fixed-width fields in offset order."""
    if not isinstance(parameters, list):
        raise ContractError("InvalidManifest", "template parameters must be an array")
    names = set()
    for slot in parameters:
        if not isinstance(slot, dict) or slot.keys() != {"name", "offset", "length"}:
            raise ContractError("InvalidManifest", "invalid template parameter fields")
        name, offset, length = slot["name"], slot["offset"], slot["length"]
        if (not isinstance(name, str) or not name or name in names
                or type(offset) is not int or type(length) is not int or not 0 <= offset < offset + length <= script_size):
            raise ContractError("InvalidManifest", "invalid template parameter name or range")
        names.add(name)
    slots = sorted(parameters, key=lambda slot: slot["offset"])
    end = 0
    for slot in slots:
        if slot["offset"] < end:
            raise ContractError("InvalidManifest", "overlapping template parameters")
        end = slot["offset"] + slot["length"]
    return slots


class ProjectContract:
    def __init__(self, manifest, approved_digest):
        path = Path(manifest).resolve()
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != approved_digest:
            raise ContractError("UnapprovedManifest", "manifest differs from local approval")
        self.digest = approved_digest
        self.package = json.loads(raw)
        if not isinstance(self.package, dict):
            raise ContractError("InvalidManifest", "manifest must be a JSON object")
        if self.package.get("abi") != ABI:
            raise ContractError("UnsupportedABI", "unknown project contract ABI")
        signer = self.package.get("signer", {})
        if not isinstance(signer, dict):
            raise ContractError("InvalidManifest", "manifest signer must be an object")
        self.max_signature_bytes = signer.get("max_signature_bytes")
        if self.max_signature_bytes is not None and (
                type(self.max_signature_bytes) is not int or not 0 < self.max_signature_bytes <= MAX_ABI_BYTES // 2):
            raise ContractError("InvalidManifest", "max_signature_bytes must fit the ABI request")
        optional = self.package.get("optional_exports", [])
        if (not isinstance(optional, list) or any(name not in OPTIONAL_METHODS for name in optional)
                or len(set(optional)) != len(optional)):
            raise ContractError("InvalidManifest", "optional_exports must list supported optional exports without duplicates")
        self.optional_exports = frozenset(optional)
        paths = self.package.get("paths")
        if not isinstance(paths, dict) or any(not isinstance(rule, dict) for rule in paths.values()):
            raise ContractError("InvalidManifest", "manifest paths must map path names to objects")
        self.module = checked_file(path.parent, self.package["module"])
        self.template = checked_file(path.parent, self.package["script"]).read_bytes()
        parameters = self.package["parameters"]
        if "build_script_pubkey" in self.optional_exports:
            parameters = validated_template_slots(parameters, len(self.template))
        self.slots = sorted((s["offset"], s["offset"]+s["length"]) for s in parameters)
        end = 0
        for start, stop in self.slots:
            if not end <= start < stop <= len(self.template):
                raise ContractError("InvalidManifest", "overlapping or out-of-range parameter layout")
            end = stop
        boundaries = {0} | {row["offset"]+1 for row in script_listing(self.template) if row["op"]=="OP_CODESEPARATOR"}
        for rule in paths.values():
            offset = rule["script_code_offset"]
            mode = rule["mode"]
            signatures = rule["signatures"]
            if offset not in boundaries or signatures not in (0, 1) or mode not in SIGHASH_TYPES:
                raise ContractError("InvalidManifest", "path has invalid signature anchor or unsupported coverage")
            if signatures == 1:
                companion = rule.get("companion_script_code_offset")
                chronicle = bool(mode & CHRONICLE)
                if ("witness_layout" in rule or rule.get("requires_chronicle", False) is not chronicle
                        or (companion is not None and (not chronicle or mode & 31 != SIGHASH_SINGLE
                                                      or companion not in boundaries))):
                    raise ContractError("InvalidManifest", "signed path metadata contradicts the approved coverage")
                continue
            if mode not in (0x41, 0x61):
                raise ContractError("InvalidManifest", "unsigned path has unsupported coverage")
            if "witness_layout" in rule or mode == 0x61:
                fields = list(SETTLEMENT_FIELDS) + (["previous_amount"] if mode == 0x41 else [])
                code = self.template[offset:]
                if mode == 0x61:
                    code = without_codeseparators(code)
                if (self.slots or rule.get("witness_layout") != "reconstructed" or rule["signatures"] != 0
                        or rule.get("requires_chronicle") is not (mode == 0x61)
                        or rule.get("authenticated_fields") != fields
                        or rule.get("script_code_sha256") != sha256(code).hexdigest()):
                    raise ContractError("InvalidManifest", "linked path metadata contradicts the approved coverage")
        for field in ("listing", "fixtures"):
            checked_file(path.parent, self.package[field])

    def call(self, method, request):
        if method not in (*REQUIRED_METHODS, *OPTIONAL_METHODS):
            raise ContractError("InvalidRequest", "unknown ABI entry")
        if method in OPTIONAL_METHODS and method not in self.optional_exports:
            return {"status": "UnsupportedCapability", "detail": f"manifest does not declare {method}"}
        runner = Path(__file__).with_name("contract_runtime.mjs")
        payload = json.dumps(request)
        if len(payload) > MAX_ABI_BYTES:
            raise ContractError("RequestTooLarge", f"{method} request exceeds the ABI message limit")
        try:
            proc = subprocess.run(["node", "--no-warnings", str(runner), str(self.module),
                                   self.package["module"]["sha256"], method], input=payload,
                                  capture_output=True, text=True, check=True, timeout=15)
            return json.loads(proc.stdout)
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            raise ContractError("ModuleFailure", f"{method}: {exc}") from exc

    def build_script_pubkey(self, template, params):
        """Build and check the output Script using an approved constructor."""
        if "build_script_pubkey" not in self.optional_exports:
            raise ContractError("UnsupportedCapability", "manifest does not declare build_script_pubkey")
        identifier = self.package["profile"] + "@" + self.package["template_version"]
        if template != identifier:
            raise ContractError("UnknownTemplate", "template differs from approved manifest")
        slots = self.package["parameters"]
        if not isinstance(params, dict) or params.keys() != {slot["name"] for slot in slots}:
            raise ContractError("InvalidParameters", "expected exactly the declared parameters")
        expected = bytearray(self.template)
        for slot in slots:
            value = params[slot["name"]]
            length, start = slot["length"], slot["offset"]
            try:
                value = unhexlify(value) if isinstance(value, str) else b""
            except ValueError as error:
                raise ContractError("InvalidParameters", "parameters must be fixed-width hex strings") from error
            if len(value) != length:
                raise ContractError("InvalidParameters", "parameters must be fixed-width hex strings")
            expected[start:start + length] = value
        result = self.call("build_script_pubkey", {"template": template, "params": params})
        if not isinstance(result, dict) or not isinstance(result.get("status"), str):
            raise ContractError("InvalidResult", "build_script_pubkey must return a result object")
        if result["status"] != "Built":
            raise ContractError(result["status"], result.get("detail", "build_script_pubkey failed"))
        try:
            built = unhexlify(result["script_pubkey"])
        except (KeyError, TypeError, ValueError) as error:
            raise ContractError("InvalidResult", "build_script_pubkey must return hexadecimal script_pubkey bytes") from error
        if built != expected:
            raise ContractError("InvalidResult", "module scriptPubKey differs from approved template and parameters")
        return built

    def matches(self, lock):
        if len(lock) != len(self.template):
            return False
        end = 0
        for start, stop in self.slots:
            if lock[end:start] != self.template[end:start]:
                return False
            end = stop
        return lock[end:] == self.template[end:]

    def recognize(self, parent, vout, pubkey=b""):
        if not 0 <= vout < len(parent.outputs):
            raise ContractError("MissingContext", "prevout index absent from parent")
        output = parent.outputs[vout]
        if not self.matches(output.script):
            return {"status":"NoMatch"}
        return self.call("recognize", {"prevout":{"outpoint":Input(parent.txid_wire(), vout).outpoint().hex(),
                                                 "amount":output.value, "lock":output.script.hex()}, "pubkey":pubkey.hex()})

    def request(self, parent, tx, index, path, pubkey=b"", *, chronicle_active=False):
        if type(index) is not int or not 0 <= index < len(tx.inputs):
            raise ContractError("CandidateMismatch", "invalid input index")
        txin = tx.inputs[index]
        if txin.txid != parent.txid_wire() or not 0 <= txin.vout < len(parent.outputs):
            raise ContractError("CandidateMismatch", "actual parent does not fund the selected input")
        prev = parent.outputs[txin.vout]
        request = {"prevout": {"outpoint": txin.outpoint().hex(), "lock": prev.script.hex(), "amount": prev.value},
                   "pubkey": pubkey.hex(), "transaction": wire_tx(tx), "input_index": index, "path": path}
        rule = self.package["paths"].get(path)
        if rule and rule["signatures"] == 1 and rule.get("requires_chronicle"):
            if chronicle_active is not True:
                raise ContractError("MissingContext", "Chronicle authorization requires an active spend context")
            request["chronicle_active"] = True
        return request

    def prepare(self, parent, tx, index, path, pubkey=b"", *, chronicle_active=False):
        request = self.request(parent, tx, index, path, pubkey, chronicle_active=chronicle_active)
        if not self.matches(parent.outputs[tx.inputs[index].vout].script):
            raise ContractError("NoMatch", "actual prevout differs from the approved template")
        rule = self.package["paths"].get(path)
        if rule is None:
            raise ContractError("UnsupportedPath", "path missing from approved manifest")
        result = self.call("prepare_spend", request)
        if result["status"] != "Prepared":
            raise ContractError(result["status"], result.get("detail", "preparation failed"))
        prev = parent.outputs[tx.inputs[index].vout]
        code = prev.script[rule["script_code_offset"]:]
        mode = rule["mode"]
        companion = False
        if rule["signatures"] == 1:
            companion_offset = rule.get("companion_script_code_offset")
            companion_code = b"" if companion_offset is None else prev.script[companion_offset:]
            auth = prepare_authorization(tx, index, prev.value, mode,
                                         ordinary_code=without_codeseparators(code) if mode & CHRONICLE else code,
                                         companion_code=companion_code)
            preimage, companion = auth.preimage, auth.companion
            if companion and not companion_code:
                raise ContractError("CandidateMismatch", "unpaired Chronicle SINGLE has no approved companion")
        else:
            preimage = (preimage_otda(tx, index, without_codeseparators(code), mode)
                        if mode == 0x61 else preimage_forkid(tx, index, prev.value, code, mode))
        expected = {"candidate": sha256(tx.serialize()).hexdigest(), "outpoint": tx.inputs[index].outpoint().hex(),
                    "input_index": index, "path": path, "mode": mode, "preimage": preimage.hex(),
                    "digest": hash256(preimage).hex()}
        if companion:
            expected["companion"] = True
        if tx.inputs[index].script or result["prepared"] != expected:
            raise ContractError("CandidateMismatch", "module signing materials differ from host computation")
        return expected

    def build_script_sig(self, parent, tx, index, path, pubkey=b"", *, authorizations=(), chronicle_active=False):
        """Build the selected input's raw scriptSig from fixed public authorizations."""
        prepared = self.prepare(parent, tx, index, path, pubkey, chronicle_active=chronicle_active)
        request = self.request(parent, tx, index, path, pubkey, chronicle_active=chronicle_active)
        return self._build_script_sig(request, prepared, authorizations)

    def _build_script_sig(self, request, prepared, authorizations):
        if not isinstance(authorizations, (list, tuple)) or any(not isinstance(item, bytes) for item in authorizations):
            raise ContractError("InvalidAuthorization", "authorizations must be a sequence of bytes")
        if self.max_signature_bytes is not None and any(len(item) > self.max_signature_bytes for item in authorizations):
            raise ContractError("InvalidSignature", "signature exceeds the approved maximum size")
        request = {**request, "prepared": prepared, "authorizations": [item.hex() for item in authorizations]}
        result = self.call("build_script_sig", request)
        if not isinstance(result, dict) or not isinstance(result.get("status"), str):
            raise ContractError("InvalidResult", "build_script_sig must return a result object")
        if result["status"] != "Built":
            raise ContractError(result["status"], result.get("detail", "build_script_sig failed"))
        try:
            return unhexlify(result["script_sig"])
        except (KeyError, TypeError, ValueError) as error:
            raise ContractError("InvalidResult", "build_script_sig must return hexadecimal script_sig bytes") from error

    def spend(self, parent, tx, index, path, pubkey, authorize, verify, *, chronicle_active=False):
        """Authorize this concrete candidate, then independently check the completed transaction."""
        prepared = self.prepare(parent, tx, index, path, pubkey, chronicle_active=chronicle_active)
        rule = self.package["paths"][path]
        request = self.request(parent, tx, index, path, pubkey, chronicle_active=chronicle_active)
        authorizations = ()
        if rule["signatures"]:
            if self.max_signature_bytes is not None:
                envelope = {**request, "prepared": prepared, "authorizations": ["00" * self.max_signature_bytes]}
                if len(json.dumps(envelope)) > MAX_ABI_BYTES:
                    raise ContractError("RequestTooLarge", "scriptSig builder request exceeds the ABI message limit")
            authorizations = (authorize(parent, tx, index, path, bytes.fromhex(prepared["digest"])),)
        signed = tx.with_script(index, self._build_script_sig(request, prepared, authorizations))
        if not verify(signed):
            raise ContractError("VerificationFailed", "independent verification rejected the spend")
        return signed
