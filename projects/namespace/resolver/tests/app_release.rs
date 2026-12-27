use k256::ecdsa::{
    signature::hazmat::{PrehashSigner, PrehashVerifier},
    Signature, SigningKey,
};
use namespace_reference::types::public_key;
use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{fs, path::Path};

const DOMAIN: &[u8] = b"4thgraph.app-release/1";
const ROOT: &str = "tests/fixtures/app-release";
fn sha(bytes: &[u8]) -> String {
    hex::encode(Sha256::digest(bytes))
}
fn digest(raw: &[u8]) -> [u8; 32] {
    Sha256::new()
        .chain_update(DOMAIN)
        .chain_update((raw.len() as u64).to_be_bytes())
        .chain_update(raw)
        .finalize()
        .into()
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Release {
    schema: String,
    publisher: String,
    component: String,
    version: String,
    manifest_sha256: String,
}
fn verify(
    owner: &Value,
    raw: &[u8],
    sig: &[u8],
    manifest: &[u8],
    wasm: &[u8],
) -> Result<(), &'static str> {
    let r: Release = serde_json::from_slice(raw).map_err(|_| "statement")?;
    if r.schema != "4thgraph.app-release/1" || r.version.is_empty() {
        return Err("statement");
    }
    let key = public_key(&r.publisher).map_err(|_| "publisher")?;
    let signature = Signature::from_slice(sig).map_err(|_| "encoding")?;
    if signature.normalize_s().is_some() {
        return Err("high-s");
    }
    key.verify_prehash(&digest(raw), &signature)
        .map_err(|_| "signature")?;
    if owner["publisher"] != r.publisher {
        return Err("publisher");
    }
    if owner["component"] != r.component {
        return Err("component");
    }
    if owner["version"] != r.version {
        return Err("version");
    }
    if owner["manifest_sha256"] != r.manifest_sha256 {
        return Err("selection");
    }
    if sha(manifest) != r.manifest_sha256 {
        return Err("manifest");
    }
    let m: Value = serde_json::from_slice(manifest).map_err(|_| "manifest")?;
    let app = &m["components"][&r.component];
    if m["schema"] != "yns.4thgraph-project/1" || app["abi"] != "yns.application/1" {
        return Err("abi");
    }
    if app["module"]["bytes"] != wasm.len() || app["module"]["sha256"] != sha(wasm) {
        return Err("module");
    }
    Ok(())
}
#[test]
fn replay() {
    let root = Path::new(ROOT);
    let index: Value =
        serde_json::from_slice(&fs::read(root.join("vectors.json")).unwrap()).unwrap();
    for v in index["cases"].as_array().unwrap() {
        let read = |field: &str| fs::read(root.join(v[field].as_str().unwrap())).unwrap();
        let raw = read("statement");
        let sig = read("signature");
        assert_eq!(v["length"], raw.len());
        assert_eq!(v["digest"], hex::encode(digest(&raw)));
        assert_eq!(v["signature_hex"], hex::encode(&sig));
        let result = verify(
            &index["owner"],
            &raw,
            &sig,
            &read("manifest"),
            &read("module"),
        );
        let actual = result.err().unwrap_or("verified");
        println!("{} -> {}", v["name"], actual);
        assert_eq!(v["expected"], actual, "{}", v["name"]);
    }
}

// Public test scalars only. Generate into a fresh directory, never sign external input.
#[test]
#[ignore]
fn generate() {
    let root = std::path::PathBuf::from(std::env::var_os("VECTOR_OUT").unwrap());
    fs::create_dir(&root).unwrap();
    let put = |name: &str, b: &[u8]| fs::write(root.join(name), b).unwrap();
    // Two import-free reactors. abi_buffer returns 8, echo returns (8 << 32) | size.
    let wasm = hex::decode(concat!(
        "0061736d01000000",
        "010b0260017f017f60017f017e",
        "0303020001",
        "0503010001",
        "071e03066d656d6f727902000a6162695f6275666665720000046563686f0001",
        "0a1202040041080b0b0042084220862000ad840b"
    ))
    .unwrap();
    let mut other = wasm.clone();
    // Same-length replacement. Move both buffer and reply pointer to 16.
    let end = other.len();
    other[end - 14] = 16;
    other[end - 9] = 16;
    let bundle = |bytes: &[u8]| {
        serde_json::to_vec(&json!({"schema":"yns.4thgraph-project/1","components":{"channel":{
        "abi":"yns.application/1","entries":{"echo":"echo"},"module":{"file":"module.wasm","bytes":bytes.len(),"sha256":sha(bytes)}
    }}})).unwrap()
    };
    let manifest = bundle(&wasm);
    put("module.wasm", &wasm);
    put("other.wasm", &other);
    put("manifest.json", &manifest);
    put("other.json", &bundle(&other));
    let a = SigningKey::from_slice(&[0x41; 32]).unwrap();
    let b = SigningKey::from_slice(&[0x42; 32]).unwrap();
    let publisher = |key: &SigningKey| hex::encode(key.verifying_key().to_encoded_point(true));
    let owner = json!({"publisher":publisher(&a),"component":"channel","version":"1.0.0","manifest_sha256":sha(&manifest)});
    let mut statement = owner.clone();
    statement["schema"] = json!("4thgraph.app-release/1");
    let mut raw = serde_json::to_vec_pretty(&statement).unwrap();
    raw.push(b'\n');
    let sign = |key: &SigningKey, d: &[u8]| -> Signature { key.sign_prehash(d).unwrap() };
    let good = sign(&a, &digest(&raw));
    put("release.json", &raw);
    put("release.sig", &good.to_bytes());
    let mut cases = vec![];
    let mut add = |name: &str, s: &str, t: &str, m: &str, w: &str, expected: &str| {
        let bytes = fs::read(root.join(s)).unwrap();
        cases.push(json!({"name":name,"statement":s,"signature":t,"manifest":m,"module":w,
            "length":bytes.len(),"digest":hex::encode(digest(&bytes)),"signature_hex":hex::encode(fs::read(root.join(t)).unwrap()),"expected":expected}));
    };
    let (s, t, m, w) = (
        "release.json",
        "release.sig",
        "manifest.json",
        "module.wasm",
    );
    add("A", s, t, m, w, "verified");
    for (id, key, field, value, expected) in [
        ("B", &b, "publisher", publisher(&b), "publisher"),
        ("v2", &a, "version", "2.0.0".into(), "version"),
        (
            "different-product",
            &a,
            "component",
            "notes".into(),
            "component",
        ),
        (
            "reissued",
            &a,
            "manifest_sha256",
            sha(&bundle(&other)),
            "selection",
        ),
    ] {
        let mut r = statement.clone();
        r[field] = json!(value);
        let bytes = serde_json::to_vec(&r).unwrap();
        let file = format!("{id}.json");
        let sig = format!("{id}.sig");
        put(&file, &bytes);
        put(&sig, &sign(key, &digest(&bytes)).to_bytes());
        let (mf, code) = if id == "reissued" {
            ("other.json", "other.wasm")
        } else {
            (m, w)
        };
        add(id, &file, &sig, mf, code, expected);
    }
    let duplicate =
        String::from_utf8(raw.clone())
            .unwrap()
            .replacen('{', r#"{"version":"1.0.0","#, 1);
    put("duplicate.json", duplicate.as_bytes());
    put(
        "duplicate.sig",
        &sign(&a, &digest(duplicate.as_bytes())).to_bytes(),
    );
    add(
        "duplicate-field",
        "duplicate.json",
        "duplicate.sig",
        m,
        w,
        "statement",
    );
    let mut changed = raw.clone();
    changed[2] = b'\t';
    put("changed.json", &changed);
    add("raw-byte", "changed.json", t, m, w, "signature");
    let mut flipped = good.to_bytes();
    flipped[0] ^= 1;
    put("flipped.sig", &flipped);
    add("wrong-signature", s, "flipped.sig", m, w, "signature");
    let (r, low) = good.split_scalars();
    let high = Signature::from_scalars(r.to_bytes(), (-low).to_bytes()).unwrap();
    put("high.sig", &high.to_bytes());
    add("high-s", s, "high.sig", m, w, "high-s");
    put("der.sig", good.to_der().as_bytes());
    add("DER", s, "der.sig", m, w, "encoding");
    for (id, domain, len) in [
        (
            "domain.sig",
            b"test.other".as_slice(),
            (raw.len() as u64).to_be_bytes(),
        ),
        ("length.sig", DOMAIN, (raw.len() as u64).to_le_bytes()),
    ] {
        let d = Sha256::digest([domain, &len, &raw].concat());
        put(id, &sign(&a, &d).to_bytes());
        add(id, s, id, m, w, "signature");
    }
    add(
        "directory-replaced",
        s,
        t,
        "other.json",
        "other.wasm",
        "manifest",
    );
    add("module-replaced", s, t, m, "other.wasm", "module");
    put(
        "vectors.json",
        &serde_json::to_vec_pretty(&json!({"owner":owner,"cases":cases})).unwrap(),
    );
}
