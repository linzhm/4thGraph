//! Local immutable storage for the authenticated shared spend tree.

use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

use serde::Serialize;

use super::{key, value, Checkpoint, Coverage, Point, Proof, Snapshot, Spend};
use crate::smt::persistent::{Store, Tree, MAX_NODE_BYTES};
use crate::smt::{self, Digest};
use crate::types::{Id, Outpoint, Result};

const STATEMENT_SIZE: usize = 136;
const VIEW_DOMAIN: &[u8] = b"YNS/persistent-spend-view/v1\0";
const VIEW_TAG: &[u8] = b"YNSSPI01";
const VIEW_PREFIX_SIZE: usize = 8 + 32 + STATEMENT_SIZE;
const ROOT_OFFSET: usize = VIEW_PREFIX_SIZE;
const LOCATOR_OFFSET: usize = ROOT_OFFSET + 32;
const VIEW_RECORD_SIZE: usize = LOCATOR_OFFSET + 1 + 32;
static TEMP_SEQUENCE: AtomicU64 = AtomicU64::new(0);

/// Local policy pins. The caller authenticates the corresponding receipt independently.
#[derive(Debug, Eq, PartialEq)]
pub struct Binding {
    guest_id: Id,
    statement: [u8; STATEMENT_SIZE],
}

impl Binding {
    pub fn new(guest_id: Id, statement: &[u8]) -> Result<Self> {
        Ok(Self {
            guest_id,
            statement: statement
                .try_into()
                .map_err(|_| "expected exactly 136 spend statement bytes")?,
        })
    }

    fn check(&self, coverage: Coverage) -> Result<()> {
        coverage.check()?;
        let mut anchor: Digest = self.statement[32..64].try_into().unwrap();
        anchor.reverse();
        let anchor_height = u32::from_le_bytes(self.statement[64..68].try_into().unwrap());
        let target_height = u32::from_le_bytes(self.statement[68..72].try_into().unwrap());
        let mut target: Digest = self.statement[72..104].try_into().unwrap();
        target.reverse();
        if self.statement[..32] != coverage.chain.0
            || anchor != coverage.anchor.0
            || anchor_height != coverage.anchor_height
            || target_height != coverage.target_height
            || target != coverage.target.0
        {
            return Err(
                "spend statement does not match the independently approved coverage".into(),
            );
        }
        Ok(())
    }

    fn address(&self) -> Digest {
        let mut input = [0; VIEW_DOMAIN.len() + 32 + STATEMENT_SIZE];
        input[..VIEW_DOMAIN.len()].copy_from_slice(VIEW_DOMAIN);
        input[VIEW_DOMAIN.len()..VIEW_DOMAIN.len() + 32].copy_from_slice(&self.guest_id.0);
        input[VIEW_DOMAIN.len() + 32..].copy_from_slice(&self.statement);
        smt::hash(&input)
    }

    fn encode(&self, root: Id, locator: Option<Id>) -> [u8; VIEW_RECORD_SIZE] {
        let mut record = [0; VIEW_RECORD_SIZE];
        record[..VIEW_TAG.len()].copy_from_slice(VIEW_TAG);
        record[8..40].copy_from_slice(&self.guest_id.0);
        record[40..ROOT_OFFSET].copy_from_slice(&self.statement);
        record[ROOT_OFFSET..LOCATOR_OFFSET].copy_from_slice(&root.0);
        if let Some(id) = locator {
            record[LOCATOR_OFFSET] = 1;
            record[LOCATOR_OFFSET + 1..].copy_from_slice(&id.0);
        }
        record
    }
}

/// Successful storage operations performed by this call.
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq, Serialize)]
pub struct Io {
    pub node_reads: u64,
    pub node_writes: u64,
    pub node_reuses: u64,
    pub node_read_bytes: u64,
    pub node_written_bytes: u64,
    pub view_reads: u64,
    pub view_writes: u64,
    pub view_reuses: u64,
}

#[derive(Debug, Serialize)]
pub struct SeedResult {
    pub checkpoint: Checkpoint,
    pub locator: Option<Id>,
    pub io: Io,
}

#[derive(Debug, Serialize)]
pub struct ExtensionResult {
    pub checkpoint: Checkpoint,
    pub locator: Option<Id>,
    pub witnesses: Vec<Proof>,
    pub proofs: Vec<Proof>,
    pub io: Io,
}

#[derive(Debug, Serialize)]
pub struct LookupResult {
    pub checkpoint: Checkpoint,
    pub proofs: Vec<Proof>,
    pub io: Io,
}

fn fs_error(path: &Path, error: io::Error) -> String {
    format!("{}: {error}", path.display())
}

fn check_directory(path: &Path) -> Result<()> {
    let meta = fs::symlink_metadata(path).map_err(|error| fs_error(path, error))?;
    if !meta.is_dir() {
        return Err(format!("{} is not an index directory", path.display()));
    }
    Ok(())
}

fn sync_directory(path: &Path) -> Result<()> {
    File::open(path)
        .and_then(|directory| directory.sync_all())
        .map_err(|error| fs_error(path, error))
}

fn create_shard_directory(path: &Path) -> Result<()> {
    match fs::create_dir(path) {
        Ok(()) => sync_directory(path.parent().expect("index subdirectory has a parent")),
        Err(error) if error.kind() == io::ErrorKind::AlreadyExists => check_directory(path),
        Err(error) => Err(fs_error(path, error)),
    }
}

fn read_record(path: &Path, limit: usize) -> Result<Vec<u8>> {
    let meta = fs::symlink_metadata(path).map_err(|error| fs_error(path, error))?;
    if !meta.is_file() || meta.len() > limit as u64 {
        return Err(format!("{} is not a bounded index file", path.display()));
    }
    let mut data = Vec::new();
    File::open(path)
        .and_then(|file| file.take((limit + 1) as u64).read_to_end(&mut data))
        .map_err(|error| fs_error(path, error))?;
    if data.len() > limit {
        return Err(format!("{} exceeded the index file limit", path.display()));
    }
    Ok(data)
}

struct TemporaryFile(PathBuf);

impl Drop for TemporaryFile {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}

fn temporary(directory: &Path) -> Result<(TemporaryFile, File)> {
    loop {
        let sequence = TEMP_SEQUENCE.fetch_add(1, Ordering::Relaxed);
        let path = directory.join(format!(".stage-{}-{sequence}", std::process::id()));
        match OpenOptions::new().write(true).create_new(true).open(&path) {
            Ok(file) => return Ok((TemporaryFile(path), file)),
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(fs_error(&path, error)),
        }
    }
}

fn verify_existing(path: &Path, expected: &[u8], limit: usize) -> Result<usize> {
    let actual = read_record(path, limit)?;
    if actual != expected {
        return Err(format!(
            "{} has conflicting immutable index bytes",
            path.display()
        ));
    }
    Ok(actual.len())
}

enum WriteResult {
    Written,
    Reused(usize),
}

fn persist(path: &Path, bytes: &[u8], limit: usize) -> Result<WriteResult> {
    let directory = path.parent().expect("sharded index file has a parent");
    let result = match fs::symlink_metadata(path) {
        Ok(_) => WriteResult::Reused(verify_existing(path, bytes, limit)?),
        Err(error) if error.kind() == io::ErrorKind::NotFound => {
            let (temporary, mut stream) = temporary(directory)?;
            stream
                .write_all(bytes)
                .and_then(|_| stream.sync_all())
                .map_err(|error| fs_error(&temporary.0, error))?;
            drop(stream);
            match fs::hard_link(&temporary.0, path) {
                Ok(()) => WriteResult::Written,
                Err(error) if error.kind() == io::ErrorKind::AlreadyExists => {
                    WriteResult::Reused(verify_existing(path, bytes, limit)?)
                }
                Err(error) => return Err(fs_error(path, error)),
            }
        }
        Err(error) => return Err(fs_error(path, error)),
    };
    // Sync even on reuse: a concurrent writer may have linked the file just now.
    sync_directory(directory)?;
    Ok(result)
}

struct FileStore<'a> {
    index: &'a Path,
    io: Io,
}

impl<'a> FileStore<'a> {
    fn open(index: &'a Path) -> Result<Self> {
        check_directory(index)?;
        Ok(Self {
            index,
            io: Io::default(),
        })
    }

    fn create(index: &'a Path) -> Result<Self> {
        fs::create_dir_all(index).map_err(|error| fs_error(index, error))?;
        let store = Self::open(index)?;
        if let Some(parent) = index.parent().filter(|path| !path.as_os_str().is_empty()) {
            sync_directory(parent)?;
        }
        Ok(store)
    }

    fn location(&self, family: &str, address: Digest, create: bool) -> Result<PathBuf> {
        let encoded = hex::encode(address);
        let family = self.index.join(family);
        let shard = family.join(&encoded[..2]);
        for path in [&family, &shard] {
            if create {
                create_shard_directory(path)?;
            } else {
                check_directory(path)?;
            }
        }
        Ok(shard.join(&encoded[2..]))
    }

    fn read_view(&mut self, binding: &Binding, checkpoint: Checkpoint) -> Result<Option<Id>> {
        let path = self.location("views", binding.address(), false)?;
        let bytes = read_record(&path, VIEW_RECORD_SIZE)?;
        self.io.view_reads += 1;
        let record: [u8; VIEW_RECORD_SIZE] = bytes
            .try_into()
            .map_err(|_| "invalid persistent spend view record length")?;
        let locator = match record[LOCATOR_OFFSET] {
            0 => None,
            1 => Some(Id(record[LOCATOR_OFFSET + 1..].try_into().unwrap())),
            _ => return Err("invalid persistent spend view locator flag".into()),
        };
        if binding.encode(checkpoint.root, locator) != record {
            return Err("persistent spend view differs from the authenticated checkpoint".into());
        }
        Ok(locator)
    }

    fn write_view(
        &mut self,
        binding: &Binding,
        checkpoint: Checkpoint,
        locator: Option<Id>,
    ) -> Result<()> {
        let path = self.location("views", binding.address(), true)?;
        match persist(
            &path,
            &binding.encode(checkpoint.root, locator),
            VIEW_RECORD_SIZE,
        )? {
            WriteResult::Written => self.io.view_writes += 1,
            WriteResult::Reused(_) => {
                self.io.view_reads += 1;
                self.io.view_reuses += 1;
            }
        }
        Ok(())
    }
}

impl Store for FileStore<'_> {
    fn load(&mut self, address: Digest) -> Result<Vec<u8>> {
        let path = self.location("nodes", address, false)?;
        let data = read_record(&path, MAX_NODE_BYTES)?;
        self.io.node_reads += 1;
        self.io.node_read_bytes += data.len() as u64;
        Ok(data)
    }

    fn save(&mut self, address: Digest, encoded: &[u8]) -> Result<()> {
        if encoded.is_empty() || encoded.len() > MAX_NODE_BYTES {
            return Err("persistent spend node exceeds its encoding bounds".into());
        }
        let path = self.location("nodes", address, true)?;
        match persist(&path, encoded, MAX_NODE_BYTES)? {
            WriteResult::Written => {
                self.io.node_writes += 1;
                self.io.node_written_bytes += encoded.len() as u64;
            }
            WriteResult::Reused(len) => {
                self.io.node_reuses += 1;
                self.io.node_reads += 1;
                self.io.node_read_bytes += len as u64;
            }
        }
        Ok(())
    }
}

fn position(raw: [u8; 8]) -> Point {
    Point {
        height: u32::from_le_bytes(raw[..4].try_into().unwrap()),
        transaction_index: u32::from_le_bytes(raw[4..].try_into().unwrap()),
    }
}

fn encode_position(point: Point) -> [u8; 8] {
    let mut raw = [0; 8];
    raw[..4].copy_from_slice(&point.height.to_le_bytes());
    raw[4..].copy_from_slice(&point.transaction_index.to_le_bytes());
    raw
}

fn value_digest(raw: [u8; 8]) -> Digest {
    value(position(raw))
}

fn open_committed<'a>(
    index: &'a Path,
    binding: &Binding,
    checkpoint: Checkpoint,
) -> Result<Tree<FileStore<'a>>> {
    binding.check(checkpoint.coverage)?;
    let mut store = FileStore::open(index)?;
    let locator = store.read_view(binding, checkpoint)?.map(|id| id.0);
    Tree::open(store, locator, checkpoint.root.0, value_digest)
}

fn prove_outpoints(
    tree: &mut Tree<FileStore<'_>>,
    coverage: Coverage,
    outpoints: &[Outpoint],
) -> Result<Vec<Proof>> {
    outpoints
        .iter()
        .map(|&outpoint| {
            let (previous, path) = tree.prove(key(outpoint)?)?;
            let last_spend = previous.map(position);
            if last_spend.is_some_and(|at| !coverage.includes(at)) {
                return Err("stored spend falls outside the authenticated coverage".into());
            }
            Ok(Proof { last_spend, path })
        })
        .collect()
}

/// Import a snapshot whose checkpoint has already been verified by the caller.
pub fn seed(
    index_dir: &Path,
    binding: &Binding,
    checkpoint: Checkpoint,
    snapshot: &Snapshot,
) -> Result<SeedResult> {
    binding.check(checkpoint.coverage)?;
    if checkpoint != snapshot.checkpoint {
        return Err("spend snapshot differs from the authenticated checkpoint".into());
    }
    let rows = snapshot
        .entries
        .iter()
        .map(|entry| {
            if !checkpoint.coverage.includes(entry.at) {
                return Err("spend snapshot entry is outside the authenticated coverage".into());
            }
            Ok((key(entry.outpoint)?, encode_position(entry.at)))
        })
        .collect::<Result<Vec<_>>>()?;
    let tree = Tree::from_sorted(FileStore::create(index_dir)?, &rows, value_digest)?;
    if tree.root() != checkpoint.root.0 {
        return Err("spend snapshot leaves do not match the authenticated root".into());
    }
    let locator = tree.locator().map(Id);
    let mut store = tree.into_store();
    store.write_view(binding, checkpoint, locator)?;
    Ok(SeedResult {
        checkpoint,
        locator,
        io: store.io,
    })
}

/// Build a candidate from only the supplied new spends. Saving immutable nodes
/// does not publish the candidate as an authenticated view.
pub fn extend(
    index_dir: &Path,
    previous_binding: &Binding,
    previous: Checkpoint,
    target_binding: &Binding,
    extension: Coverage,
    spends: &[Spend],
    outpoints: &[Outpoint],
    include_witnesses: bool,
) -> Result<ExtensionResult> {
    extension.check()?;
    let old = previous.coverage;
    if previous_binding.guest_id != target_binding.guest_id
        || extension.chain != old.chain
        || extension.anchor != old.target
        || extension.anchor_height != old.target_height
        || extension.target_height <= extension.anchor_height
    {
        return Err("persistent spend extension must advance the exact prior checkpoint".into());
    }
    let coverage = Coverage {
        target: extension.target,
        target_height: extension.target_height,
        ..old
    };
    target_binding.check(coverage)?;
    let mut tree = open_committed(index_dir, previous_binding, previous)?;
    let mut witnesses = if include_witnesses {
        Vec::with_capacity(spends.len())
    } else {
        Vec::new()
    };
    let mut previous_point = None;
    for &spend in spends {
        extension.check_next(previous_point, spend.at)?;
        let (old_position, path) = tree.insert(key(spend.outpoint)?, encode_position(spend.at))?;
        let last_spend = old_position.map(position);
        if last_spend == Some(spend.at) {
            return Err("duplicate spend in a transaction".into());
        }
        if include_witnesses {
            witnesses.push(Proof { last_spend, path });
        }
        previous_point = Some(spend.at);
    }
    let proofs = prove_outpoints(&mut tree, coverage, outpoints)?;
    Ok(ExtensionResult {
        checkpoint: Checkpoint {
            coverage,
            root: Id(tree.root()),
        },
        locator: tree.locator().map(Id),
        witnesses,
        proofs,
        io: tree.into_store().io,
    })
}

/// Publish a candidate only after the caller authenticates its target receipt.
/// The root is checked against the immutable node located by the candidate.
pub fn commit(
    index_dir: &Path,
    binding: &Binding,
    checkpoint: Checkpoint,
    locator: Option<Id>,
) -> Result<SeedResult> {
    binding.check(checkpoint.coverage)?;
    let tree = Tree::open(
        FileStore::open(index_dir)?,
        locator.map(|id| id.0),
        checkpoint.root.0,
        value_digest,
    )?;
    let mut store = tree.into_store();
    store.write_view(binding, checkpoint, locator)?;
    Ok(SeedResult {
        checkpoint,
        locator,
        io: store.io,
    })
}

/// Generate only the requested paths under an already authenticated view.
pub fn lookup(
    index_dir: &Path,
    binding: &Binding,
    checkpoint: Checkpoint,
    outpoints: &[Outpoint],
) -> Result<LookupResult> {
    let mut tree = open_committed(index_dir, binding, checkpoint)?;
    let proofs = prove_outpoints(&mut tree, checkpoint.coverage, outpoints)?;
    Ok(LookupResult {
        checkpoint,
        proofs,
        io: tree.into_store().io,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::currentness::{build_snapshot, extend_snapshot};

    struct TestIndex(PathBuf);

    impl TestIndex {
        fn new() -> Self {
            loop {
                let sequence = TEMP_SEQUENCE.fetch_add(1, Ordering::Relaxed);
                let path = std::env::temp_dir().join(format!(
                    "yns-persistent-spend-test-{}-{sequence}",
                    std::process::id()
                ));
                match fs::create_dir(&path) {
                    Ok(()) => return Self(path),
                    Err(error) if error.kind() == io::ErrorKind::AlreadyExists => continue,
                    Err(error) => panic!("create test index: {error}"),
                }
            }
        }
    }

    impl Drop for TestIndex {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn coverage() -> Coverage {
        Coverage {
            chain: Id([1; 32]),
            anchor: Id([2; 32]),
            anchor_height: 153,
            target: Id([3; 32]),
            target_height: 160,
        }
    }

    fn next(old: Coverage, block: u8) -> Coverage {
        Coverage {
            chain: old.chain,
            anchor: old.target,
            anchor_height: old.target_height,
            target: Id([block; 32]),
            target_height: old.target_height + 2,
        }
    }

    fn binding(coverage: Coverage, view_digest_byte: u8) -> Binding {
        let mut statement = [view_digest_byte; STATEMENT_SIZE];
        statement[..32].copy_from_slice(&coverage.chain.0);
        statement[32..64].copy_from_slice(&coverage.anchor.0);
        statement[32..64].reverse();
        statement[64..68].copy_from_slice(&coverage.anchor_height.to_le_bytes());
        statement[68..72].copy_from_slice(&coverage.target_height.to_le_bytes());
        statement[72..104].copy_from_slice(&coverage.target.0);
        statement[72..104].reverse();
        Binding::new(Id([17; 32]), &statement).unwrap()
    }

    fn outpoint(tag: u8) -> Outpoint {
        Outpoint {
            txid: Id([tag; 32]),
            vout: 0,
        }
    }

    fn at(tag: u8, height: u32) -> Spend {
        Spend {
            outpoint: outpoint(tag),
            at: Point {
                height,
                transaction_index: 1,
            },
        }
    }

    #[test]
    fn candidate_and_published_views_match_snapshot_reference() {
        let index = TestIndex::new();
        let old = coverage();
        let delta = next(old, 4);
        let old_binding = binding(old, 7);
        let new_binding = binding(
            Coverage {
                target: delta.target,
                target_height: delta.target_height,
                ..old
            },
            8,
        );
        let outpoints = [outpoint(9), outpoint(10), outpoint(11)];
        let initial = build_snapshot(old, &[at(9, 156), at(10, 157)], &outpoints, true).unwrap();
        let previous = initial.snapshot.checkpoint;
        let seeded = seed(&index.0, &old_binding, previous, &initial.snapshot).unwrap();
        assert_eq!(seeded.io.node_writes, 3);
        assert_eq!(seeded.io.view_writes, 1);

        let changes = [at(11, 161), at(9, 162)];
        let independent = extend_snapshot(
            previous,
            &initial.snapshot,
            delta,
            &changes,
            &outpoints,
            true,
        )
        .unwrap();
        let candidate = extend(
            &index.0,
            &old_binding,
            previous,
            &new_binding,
            delta,
            &changes,
            &outpoints,
            true,
        )
        .unwrap();
        assert_eq!(candidate.checkpoint, independent.snapshot.checkpoint);
        assert_eq!(candidate.proofs, independent.proofs);
        assert_eq!(candidate.witnesses, independent.witnesses);
        assert_eq!(candidate.io.view_writes, 0);
        assert!(lookup(&index.0, &new_binding, candidate.checkpoint, &outpoints).is_err());

        let observed = lookup(&index.0, &old_binding, previous, &outpoints).unwrap();
        assert_eq!(observed.proofs, initial.proofs);
        assert_eq!(observed.io.node_writes, 0);
        let index_path = &index.0;
        let candidate_root = candidate.checkpoint;
        let locator = candidate.locator;
        let (first, second) = std::thread::scope(|threads| {
            let a = threads.spawn(|| commit(index_path, &new_binding, candidate_root, locator));
            let b = threads.spawn(|| commit(index_path, &new_binding, candidate_root, locator));
            (a.join().unwrap().unwrap(), b.join().unwrap().unwrap())
        });
        assert_eq!(first.io.view_writes + second.io.view_writes, 1);
        assert_eq!(first.io.view_reuses + second.io.view_reuses, 1);
        let current = lookup(&index.0, &new_binding, candidate.checkpoint, &outpoints).unwrap();
        assert_eq!(current.proofs, independent.proofs);
        assert_eq!(current.io.node_writes, 0);
        assert_eq!(current.io.view_reads, 1);
        assert_eq!(
            lookup(&index.0, &old_binding, previous, &outpoints)
                .unwrap()
                .proofs,
            initial.proofs
        );
    }

    #[test]
    fn same_smt_root_keeps_exact_view_and_guest_bindings() {
        let index = TestIndex::new();
        let old = coverage();
        let previous = build_snapshot(old, &[], &[], false).unwrap().snapshot;
        let old_binding = binding(old, 7);
        let seeded = seed(&index.0, &old_binding, previous.checkpoint, &previous).unwrap();
        assert_eq!(seeded.locator, None);
        assert_eq!(seeded.io.node_writes, 0);

        for block in [4, 5] {
            let delta = next(old, block);
            let view = Coverage {
                target: delta.target,
                target_height: delta.target_height,
                ..old
            };
            let next_binding = binding(view, block);
            let candidate = extend(
                &index.0,
                &old_binding,
                previous.checkpoint,
                &next_binding,
                delta,
                &[],
                &[],
                false,
            )
            .unwrap();
            assert_eq!(candidate.checkpoint.root, previous.checkpoint.root);
            assert!(lookup(&index.0, &next_binding, candidate.checkpoint, &[]).is_err());
            commit(
                &index.0,
                &next_binding,
                candidate.checkpoint,
                candidate.locator,
            )
            .unwrap();
            assert!(lookup(&index.0, &next_binding, candidate.checkpoint, &[]).is_ok());
            assert!(lookup(
                &index.0,
                &binding(view, block + 20),
                candidate.checkpoint,
                &[]
            )
            .is_err());
            let other_guest = Binding::new(Id([19; 32]), &next_binding.statement).unwrap();
            assert!(lookup(&index.0, &other_guest, candidate.checkpoint, &[]).is_err());
        }
    }

    #[test]
    fn rejects_corrupt_node_and_conflicting_view_record() {
        let index = TestIndex::new();
        let old = coverage();
        let pins = binding(old, 7);
        let state = build_snapshot(old, &[at(9, 156)], &[], false)
            .unwrap()
            .snapshot;
        let checkpoint = state.checkpoint;
        let sealed = seed(&index.0, &pins, checkpoint, &state).unwrap();
        let node = FileStore::open(&index.0)
            .unwrap()
            .location("nodes", sealed.locator.unwrap().0, false)
            .unwrap();
        let view = FileStore::open(&index.0)
            .unwrap()
            .location("views", pins.address(), false)
            .unwrap();
        let view_original = fs::read(&view).unwrap();
        let mut corrupted = view_original.clone();
        corrupted[ROOT_OFFSET] ^= 1;
        fs::write(&view, &corrupted).unwrap();
        assert!(lookup(&index.0, &pins, checkpoint, &[outpoint(9)]).is_err());
        assert!(commit(&index.0, &pins, checkpoint, sealed.locator).is_err());
        assert_eq!(fs::read(&view).unwrap(), corrupted);
        fs::write(&view, view_original).unwrap();
        fs::write(&node, [0xff; MAX_NODE_BYTES + 1]).unwrap();
        assert!(lookup(&index.0, &pins, checkpoint, &[outpoint(9)]).is_err());
    }
}
