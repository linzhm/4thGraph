//! Verify selected application bytes and describe calls without acquiring authority.
use serde::de::{Deserializer, MapAccess, Visitor};
use serde_json::{value::RawValue, Value};
use sha2::{Digest, Sha256};
use std::sync::Arc;
use std::{
    collections::{BTreeMap, BTreeSet},
    fmt,
    ops::Range,
};
use wasmparser::{ExternalKind, Parser, Payload, Validator};

pub const LIMIT: usize = 8 * 1024 * 1024;
#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum Error {
    Approval,
    Declaration,
    Duplicate,
    Module,
    Export,
    Mode,
    Entry,
    Imports,
    Target,
    Resource,
    Transfer,
}
impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "application: {self:?}")
    }
}
impl std::error::Error for Error {}
#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum Mode {
    Session,
    Ordinary,
    Compute,
}
#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum Abi {
    V1,
    V2,
    V3,
}

// Inspect only the scopes selected by #506. Normal JSON maps discard
// repeated keys, including two spellings of the same escaped name.
struct Fields;
impl<'de> Visitor<'de> for Fields {
    type Value = Vec<(String, &'de RawValue)>;
    fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.write_str("object")
    }
    fn visit_map<M: MapAccess<'de>>(self, mut map: M) -> Result<Self::Value, M::Error> {
        let mut fields = Vec::new();
        while let Some(pair) = map.next_entry()? {
            fields.push(pair)
        }
        Ok(fields)
    }
}
fn fields<'a>(raw: &'a str, keys: &[&str]) -> Result<BTreeMap<String, &'a RawValue>, Error> {
    let mut result = BTreeMap::new();
    let pairs = serde_json::Deserializer::from_str(raw)
        .deserialize_map(Fields)
        .map_err(|_| Error::Declaration)?;
    for (key, value) in pairs {
        if (keys.is_empty() || keys.contains(&key.as_str())) && result.insert(key, value).is_some()
        {
            return Err(Error::Duplicate);
        }
    }
    Ok(result)
}
fn duplicates(raw: &str, name: &str, abi: Abi) -> Result<(), Error> {
    let root = fields(raw, &["schema", "components"])?;
    let components = fields(root["components"].get(), &[name])?;
    let selected = components.get(name).ok_or(Error::Declaration)?.get();
    if abi == Abi::V2 {
        fields(selected, &["abi"])?;
    } else {
        let app = fields(selected, &[])?;
        for key in ["entries", "module", "resources"] {
            fields(app.get(key).ok_or(Error::Declaration)?.get(), &[])?;
        }
    }
    Ok(())
}
fn names(value: &Value, unique: bool) -> Result<Vec<String>, Error> {
    let mut seen = BTreeSet::new();
    value
        .as_array()
        .ok_or(Error::Declaration)?
        .iter()
        .map(|v| {
            let s = v.as_str().ok_or(Error::Declaration)?;
            if !(1..=64).contains(&s.len())
                || !s.as_bytes()[0].is_ascii_lowercase()
                || !s.bytes().all(|b| {
                    b.is_ascii_lowercase() || b.is_ascii_digit() || matches!(b, b'-' | b'_')
                })
                || (unique && !seen.insert(s))
            {
                return Err(Error::Declaration);
            }
            Ok(s.to_owned())
        })
        .collect()
}

/// A verified selection borrowing the exact module bytes.
///
/// ```
/// use fourthgraph_application::{Application, Mode, Error};
/// fn prepare(raw: &[u8], pin: &str, wasm: &[u8]) -> Result<(), Error> {
///     let app = Application::verify(raw, pin, "a", wasm)?;
///     // Compile app.wasm() once with the host engine.
///     let echo = app.bind("echo", Mode::Compute)?;
///     // The provider separately binds echo.requirements() to live resources.
///     echo.check_frame("a", "echo", 5, |_| unreachable!())?;
///     // Instantiate with no imports and invoke echo.entry() in a fresh store.
///     Ok(())
/// }
/// ```
pub struct Application<'a> {
    wasm: &'a [u8],
    component: String,
    abi: Abi,
    entries: BTreeMap<String, Arc<[String]>>,
    imports: bool,
}
fn digest(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}
impl<'a> Application<'a> {
    /// The caller supplies the approved digest independently of the bundle.
    pub fn verify(
        raw: &[u8],
        approved: &str,
        component: &str,
        wasm: &'a [u8],
    ) -> Result<Self, Error> {
        if digest(raw) != approved {
            return Err(Error::Approval);
        }
        let text = std::str::from_utf8(raw).map_err(|_| Error::Declaration)?;
        let doc: Value = serde_json::from_str(text).map_err(|_| Error::Declaration)?;
        if doc["schema"] != "yns.4thgraph-project/1" {
            return Err(Error::Declaration);
        }
        let app = &doc["components"][component];
        let abi = match app["abi"].as_str() {
            Some("yns.application/1") => Abi::V1,
            Some("yns.application/2") => Abi::V2,
            Some("yns.application/3") => Abi::V3,
            _ => return Err(Error::Declaration),
        };
        if abi != Abi::V1 {
            duplicates(text, component, abi)?;
        }
        let mut entries = BTreeMap::new();
        let declared = app["entries"].as_object().ok_or(Error::Declaration)?;
        let resources = &app["resources"];
        if abi == Abi::V3
            && (declared.is_empty()
                || resources.as_object().map(|r| r.len()) != Some(declared.len()))
        {
            return Err(Error::Declaration);
        }
        let common: Arc<[String]> = if abi == Abi::V2 {
            names(resources, false)?.into()
        } else {
            Arc::default()
        };
        for (key, value) in declared {
            let required = if abi == Abi::V3 {
                if key.is_empty() || value != key {
                    return Err(Error::Declaration);
                }
                names(&resources[key], true)?.into()
            } else {
                common.clone()
            };
            entries.insert(key.clone(), required);
        }
        let module = &app["module"];
        if module["bytes"].as_f64() != Some(wasm.len() as f64)
            || module["sha256"] != digest(wasm)
            || !Parser::is_core_wasm(wasm)
        {
            return Err(Error::Module);
        }
        Validator::new()
            .validate_all(wasm)
            .map_err(|_| Error::Module)?;
        let mut imports = false;
        let mut exports = BTreeMap::new();
        for payload in Parser::new(0).parse_all(wasm) {
            match payload.map_err(|_| Error::Module)? {
                Payload::ImportSection(section) => imports = section.count() != 0,
                Payload::ExportSection(section) => {
                    for item in section {
                        let export = item.map_err(|_| Error::Module)?;
                        exports.insert(export.name, export.kind);
                    }
                }
                _ => (),
            }
        }
        // The /2 reader adapter resolves exports only when invoked.
        if abi != Abi::V2
            && (exports.get("memory") != Some(&ExternalKind::Memory)
                || std::iter::once("abi_buffer")
                    .chain(entries.keys().map(String::as_str))
                    .any(|key| exports.get(key) != Some(&ExternalKind::Func)))
        {
            return Err(Error::Export);
        }
        Ok(Self {
            wasm,
            component: component.into(),
            abi,
            entries,
            imports,
        })
    }
    pub fn wasm(&self) -> &'a [u8] {
        self.wasm
    }
    pub fn abi(&self) -> Abi {
        self.abi
    }
    pub fn entries(&self) -> impl Iterator<Item = &str> {
        self.entries.keys().map(String::as_str)
    }
    pub fn bind(&self, entry: &str, mode: Mode) -> Result<Call<'_>, Error> {
        match (self.abi, mode) {
            (Abi::V1, Mode::Session)
            | (Abi::V2 | Abi::V3, Mode::Ordinary)
            | (Abi::V3, Mode::Compute) => (),
            _ => return Err(Error::Mode),
        }
        let (entry, required) = self.entries.get_key_value(entry).ok_or(Error::Entry)?;
        if mode == Mode::Compute && self.imports {
            return Err(Error::Imports);
        }
        Ok(Call {
            component: &self.component,
            entry,
            required,
            mode,
            abi: self.abi,
        })
    }
}

/// A fixed selection, never a grant. The host owns the live reader map.
pub struct Call<'a> {
    component: &'a str,
    entry: &'a str,
    required: &'a [String],
    mode: Mode,
    abi: Abi,
}
impl Call<'_> {
    pub fn requirements(&self) -> &[String] {
        self.required
    }
    pub fn entry(&self) -> &str {
        self.entry
    }
    pub fn mode(&self) -> Mode {
        self.mode
    }
    /// Check before every instantiation. For /2 the host filters optional
    /// readers to the declared names. Private computation receives no readers.
    pub fn check_frame(
        &self,
        component: &str,
        entry: &str,
        len: usize,
        mut live: impl FnMut(&str) -> bool,
    ) -> Result<(), Error> {
        if component != self.component || entry != self.entry {
            return Err(Error::Target);
        }
        if !(1..=LIMIT).contains(&len) {
            return Err(Error::Transfer);
        }
        if self.mode == Mode::Ordinary
            && self.abi == Abi::V3
            && !self.required.iter().all(|s| live(s))
        {
            return Err(Error::Resource);
        }
        Ok(())
    }
}
fn range(pointer: u32, len: usize, memory: usize) -> Result<Range<usize>, Error> {
    let start = pointer as usize;
    let end = start.checked_add(len).ok_or(Error::Transfer)?;
    if !(1..=LIMIT).contains(&len) || end > memory {
        return Err(Error::Transfer);
    }
    Ok(start..end)
}
pub fn input_range(pointer: u32, len: usize, memory: usize) -> Result<Range<usize>, Error> {
    if pointer == 0 {
        return Err(Error::Transfer);
    }
    range(pointer, len, memory)
}
pub fn reply_range(result: u64, memory: usize) -> Result<Range<usize>, Error> {
    range((result >> 32) as u32, result as u32 as usize, memory)
}
