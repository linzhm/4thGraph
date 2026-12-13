"""Compare artifact sizes and content identities reported by source builds."""

from collections.abc import Mapping
import re

from fourthgraph.compiler.api import BUILD_SCHEMA, KINDS


_PACKAGE_SCHEMA = "4thgraph.forth-wasm-package/1"
_PACKAGE_CORE = {"contract.wasm": "wasm", "abi.json": "abi"}
_TEMPLATE_ROLES = {"script": "template_script", "slots": "template_slots", "compressed": "template_compressed"}
_ARTIFACT_PATH = re.compile(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*")
_TEMPLATE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_SHA256 = re.compile(r"[0-9a-fA-F]{64}")


def _artifact(size, digest, *, role=None, path=None):
    if type(size) is not int or size < 0:
        raise ValueError("artifact size must be a nonnegative integer")
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        raise ValueError("artifact SHA256 must have 64 hexadecimal digits")
    record = {"bytes": size, "sha256": digest.lower()}
    if role is not None:
        if not isinstance(role, str) or not role.strip():
            raise ValueError("artifact role must be a nonempty string")
        record["role"] = role
    if path is not None:
        if (not isinstance(path, str) or not _ARTIFACT_PATH.fullmatch(path)
                or any(part in {".", ".."} for part in path.split("/"))):
            raise ValueError("artifact path must be relative to its build package")
        record["path"] = path
    return record


def _template_artifacts(templates, paths):
    if not isinstance(templates, Mapping):
        raise ValueError("script_templates must map template names to artifact paths")
    roles = {}
    names = set()
    for name, template in templates.items():
        if not isinstance(name, str) or not _TEMPLATE_NAME.fullmatch(name) or name.casefold() in names:
            raise ValueError("invalid or duplicate script template name")
        if not isinstance(template, Mapping) or not {"script", "slots"} <= template.keys():
            raise ValueError(f"script template {name!r} requires script and slots paths")
        names.add(name.casefold())
        for field, role in _TEMPLATE_ROLES.items():
            if field not in template:
                continue
            path = template[field]
            if not isinstance(path, str) or path not in paths or path in roles or path in _PACKAGE_CORE:
                raise ValueError(f"invalid or reused {field} artifact path for script template {name!r}")
            roles[path] = (f"template:{name}:{field}", role)
    return roles


def _package_artifacts(package):
    if not isinstance(package, Mapping) or package.get("schema") != _PACKAGE_SCHEMA:
        raise ValueError(f"expected a {_PACKAGE_SCHEMA} package")
    paths = package.get("artifacts")
    if not isinstance(paths, Mapping) or not _PACKAGE_CORE.keys() <= paths.keys():
        raise ValueError("WASM package requires contract.wasm and abi.json artifacts")
    templates = _template_artifacts(package.get("script_templates", {}), paths)
    artifacts = {}
    for path, record in paths.items():
        if not isinstance(path, str) or not isinstance(record, Mapping):
            raise ValueError("package artifacts must map paths to metadata")
        if path in templates:
            identity, role = templates[path]
        elif path in _PACKAGE_CORE:
            identity = role = _PACKAGE_CORE[path]
        else:
            identity = f"file:{path}"
            role = "manifest" if path.rsplit("/", 1)[-1].endswith("manifest.json") else "file"
        artifacts[identity] = _artifact(record.get("bytes"), record.get("sha256"), role=role, path=path)
    return dict(sorted(artifacts.items()))


def build_artifacts(result):
    """Extract normalized artifact metadata from a successful build receipt."""
    if (not isinstance(result, Mapping) or result.get("schema") != BUILD_SCHEMA
            or result.get("status") != "passed" or result.get("kind") not in (*KINDS, "experiment")):
        raise ValueError(f"expected a successful {BUILD_SCHEMA} result")
    if result["kind"] == "wasm":
        return _package_artifacts(result.get("package"))
    artifact = result.get("artifact")
    if not isinstance(artifact, Mapping):
        raise ValueError("Script build requires artifact metadata")
    return {"script": _artifact(artifact.get("script_bytes"), artifact.get("script_sha256"), role="script")}


def _normalized_artifacts(artifacts):
    if not isinstance(artifacts, Mapping):
        raise ValueError("artifacts must map identities to metadata")
    records = {}
    for identity, artifact in artifacts.items():
        if not isinstance(identity, str) or not identity.strip() or not isinstance(artifact, Mapping):
            raise ValueError("artifacts must map nonempty identities to metadata")
        records[identity] = _artifact(
            artifact.get("bytes"), artifact.get("sha256"), role=artifact.get("role"), path=artifact.get("path"),
        )
    return records


def compare_artifacts(baseline, candidate):
    """Pair artifacts by identity and report candidate-minus-baseline deltas."""
    baseline = _normalized_artifacts(baseline)
    candidate = _normalized_artifacts(candidate)
    differences = {}
    for identity in sorted(baseline.keys() | candidate.keys()):
        before = baseline.get(identity)
        after = candidate.get(identity)
        before_size = before["bytes"] if before else 0
        after_size = after["bytes"] if after else 0
        delta = after_size - before_size
        if before is None:
            status = "added"
        elif after is None:
            status = "removed"
        elif delta or before["sha256"] != after["sha256"]:
            status = "changed"
        else:
            status = "unchanged"
        differences[identity] = {
            "baseline": before,
            "candidate": after,
            "delta_bytes": delta,
            "percent_change": 100 * delta / before_size if before_size else None,
            "status": status,
        }
    return differences
