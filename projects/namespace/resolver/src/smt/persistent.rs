//! Immutable compressed SMT nodes, authenticated lazily below a trusted root.

use super::{
    empty_nodes, empty_root, hash_branch, hash_leaf, hash_parent, right_at, Digest, Proof, Sibling,
    KEY_BITS,
};
use sha2::{Digest as _, Sha256};

const LEAF: u8 = 1;
const BRANCH: u8 = 2;
const SUMMARY_BYTES: usize = 32 + 2 + 32 + 32;
const LEAF_BYTES: usize = 1 + 32 + 8;
pub(crate) const MAX_NODE_BYTES: usize = 1 + 2 + 2 * SUMMARY_BYTES;

type RawValue = [u8; 8];
type ValueDigest = fn(RawValue) -> Digest;
type Result<T> = std::result::Result<T, String>;

pub(crate) trait Store {
    fn load(&mut self, address: Digest) -> Result<Vec<u8>>;
    fn save(&mut self, address: Digest, encoded: &[u8]) -> Result<()>;
}

pub(crate) fn node_address(encoded: &[u8]) -> Digest {
    let mut digest = Sha256::new();
    digest.update(b"YNS/persistent-smt/v1\0");
    digest.update(encoded);
    digest.finalize().into()
}

#[derive(Clone, Copy, Eq, PartialEq)]
struct Summary {
    key: Digest,
    depth: usize,
    hash: Digest,
    address: Digest,
}

impl Summary {
    fn decode(raw: &[u8]) -> Self {
        Self {
            key: raw[..32].try_into().unwrap(),
            depth: usize::from(u16::from_le_bytes(raw[32..34].try_into().unwrap())),
            hash: raw[34..66].try_into().unwrap(),
            address: raw[66..98].try_into().unwrap(),
        }
    }

    fn encode(self, raw: &mut Vec<u8>) {
        raw.extend_from_slice(&self.key);
        raw.extend_from_slice(&(self.depth as u16).to_le_bytes());
        raw.extend_from_slice(&self.hash);
        raw.extend_from_slice(&self.address);
    }

    fn hash_at(self, depth: usize) -> Digest {
        let mut hash = self.hash;
        let empty = empty_nodes();
        for parent in (depth..self.depth).rev() {
            hash = hash_parent(&self.key, parent, &hash, &empty[parent + 1]);
        }
        hash
    }
}

fn common_depth(left: &Digest, right: &Digest) -> usize {
    left.iter()
        .zip(right)
        .enumerate()
        .find_map(|(index, (&a, &b))| {
            let diff = a ^ b;
            (diff != 0).then(|| index * 8 + diff.leading_zeros() as usize)
        })
        .unwrap_or(KEY_BITS)
}

#[derive(Clone, Copy)]
struct Branch {
    depth: usize,
    children: [Summary; 2],
    hashes: [Digest; 2],
}

impl Branch {
    fn from_children(children: [Summary; 2]) -> Result<Self> {
        let [left, right] = children;
        let depth = common_depth(&left.key, &right.key);
        if depth >= KEY_BITS
            || right_at(&left.key, depth)
            || !right_at(&right.key, depth)
            || left.address == right.address
            || children.iter().any(|child| {
                child.depth <= depth
                    || child.depth > KEY_BITS
                    || child.hash == empty_nodes()[child.depth]
            })
        {
            return Err("persistent SMT branch has invalid child scopes".into());
        }
        let hashes = children.map(|child| child.hash_at(depth + 1));
        Ok(Self {
            depth,
            children,
            hashes,
        })
    }
}

#[derive(Clone, Copy)]
enum Node {
    Leaf { key: Digest, value: RawValue },
    Branch(Branch),
}

impl Node {
    fn decode(raw: &[u8]) -> Result<Self> {
        match (raw.first().copied(), raw.len()) {
            (Some(LEAF), LEAF_BYTES) => Ok(Self::Leaf {
                key: raw[1..33].try_into().unwrap(),
                value: raw[33..].try_into().unwrap(),
            }),
            (Some(BRANCH), MAX_NODE_BYTES) => {
                let depth = usize::from(u16::from_le_bytes(raw[1..3].try_into().unwrap()));
                let children = [
                    Summary::decode(&raw[3..3 + SUMMARY_BYTES]),
                    Summary::decode(&raw[3 + SUMMARY_BYTES..]),
                ];
                let branch = Branch::from_children(children)?;
                if branch.depth != depth {
                    return Err("persistent SMT branch depth disagrees with its children".into());
                }
                Ok(Self::Branch(branch))
            }
            _ => Err("invalid persistent SMT node encoding".into()),
        }
    }

    fn encode(self) -> Vec<u8> {
        match self {
            Self::Leaf { key, value } => {
                let mut raw = Vec::with_capacity(LEAF_BYTES);
                raw.push(LEAF);
                raw.extend_from_slice(&key);
                raw.extend_from_slice(&value);
                raw
            }
            Self::Branch(branch) => {
                let mut raw = Vec::with_capacity(MAX_NODE_BYTES);
                raw.push(BRANCH);
                raw.extend_from_slice(&(branch.depth as u16).to_le_bytes());
                for child in branch.children {
                    child.encode(&mut raw);
                }
                raw
            }
        }
    }

    fn summary(self, address: Digest, value_digest: ValueDigest) -> Summary {
        let (key, depth, hash) = match self {
            Self::Leaf { key, value } => (key, KEY_BITS, hash_leaf(&key, &value_digest(value))),
            Self::Branch(branch) => {
                let hash = hash_branch(&branch.hashes[0], &branch.hashes[1]);
                (branch.children[0].key, branch.depth, hash)
            }
        };
        Summary {
            key,
            depth,
            hash,
            address,
        }
    }

    fn save(self, store: &mut impl Store, value_digest: ValueDigest) -> Result<StoredNode> {
        let raw = self.encode();
        let address = node_address(&raw);
        let summary = self.summary(address, value_digest);
        store.save(address, &raw)?;
        Ok(StoredNode {
            summary,
            node: self,
        })
    }
}

#[derive(Clone, Copy)]
struct StoredNode {
    summary: Summary,
    node: Node,
}

impl StoredNode {
    fn load(store: &mut impl Store, address: Digest, value_digest: ValueDigest) -> Result<Self> {
        let raw = store.load(address)?;
        if raw.len() > MAX_NODE_BYTES || node_address(&raw) != address {
            return Err("persistent SMT node content address does not match".into());
        }
        let node = Node::decode(&raw)?;
        Ok(Self {
            summary: node.summary(address, value_digest),
            node,
        })
    }
}

#[derive(Default)]
struct Search {
    previous: Option<RawValue>,
    split: Option<(usize, Summary)>,
    proof: Proof,
}

pub(crate) struct Tree<S> {
    store: S,
    root: Option<StoredNode>,
    value_digest: ValueDigest,
}

impl<S: Store> Tree<S> {
    /// Build the final compressed nodes once. The caller can authenticate the
    /// resulting SMT root before publishing its locator.
    pub(crate) fn from_sorted(
        mut store: S,
        rows: &[(Digest, RawValue)],
        value_digest: ValueDigest,
    ) -> Result<Self> {
        if rows.windows(2).any(|pair| pair[0].0 >= pair[1].0) {
            return Err("persistent SMT seed must use unique ascending keys".into());
        }
        let root = if rows.is_empty() {
            None
        } else {
            Some(Self::save_sorted(&mut store, rows, value_digest)?)
        };
        Ok(Self {
            store,
            root,
            value_digest,
        })
    }

    fn save_sorted(
        store: &mut S,
        rows: &[(Digest, RawValue)],
        value_digest: ValueDigest,
    ) -> Result<StoredNode> {
        if let [(key, value)] = rows {
            return Node::Leaf {
                key: *key,
                value: *value,
            }
            .save(store, value_digest);
        }
        let depth = common_depth(&rows[0].0, &rows[rows.len() - 1].0);
        let split = rows.partition_point(|(key, _)| !right_at(key, depth));
        let left = Self::save_sorted(store, &rows[..split], value_digest)?;
        let right = Self::save_sorted(store, &rows[split..], value_digest)?;
        Node::Branch(Branch::from_children([left.summary, right.summary])?)
            .save(store, value_digest)
    }

    /// The locator suggests where to read. Only the independently known root
    /// authenticates the logical tree.
    pub(crate) fn open(
        mut store: S,
        locator: Option<Digest>,
        root: Digest,
        value_digest: ValueDigest,
    ) -> Result<Self> {
        let stored = locator
            .map(|address| StoredNode::load(&mut store, address, value_digest))
            .transpose()?;
        let tree = Self {
            store,
            root: stored,
            value_digest,
        };
        if tree.root() != root {
            return Err("persistent SMT locator does not match the authenticated root".into());
        }
        Ok(tree)
    }

    pub(crate) fn root(&self) -> Digest {
        self.root
            .map_or_else(empty_root, |root| root.summary.hash_at(0))
    }

    pub(crate) fn locator(&self) -> Option<Digest> {
        self.root.map(|root| root.summary.address)
    }

    pub(crate) fn into_store(self) -> S {
        self.store
    }

    pub(crate) fn prove(&mut self, key: Digest) -> Result<(Option<RawValue>, Proof)> {
        let found = self.search(&key, None)?;
        Ok((found.previous, found.proof))
    }

    pub(crate) fn insert(
        &mut self,
        key: Digest,
        value: RawValue,
    ) -> Result<(Option<RawValue>, Proof)> {
        let mut ancestors = Vec::new();
        let found = self.search(&key, Some(&mut ancestors))?;
        if found.previous == Some(value) {
            return Ok((found.previous, found.proof));
        }
        let mut next = Node::Leaf { key, value }.save(&mut self.store, self.value_digest)?;
        if let Some((depth, former)) = found.split {
            let children = if right_at(&key, depth) {
                [former, next.summary]
            } else {
                [next.summary, former]
            };
            next = Node::Branch(Branch::from_children(children)?)
                .save(&mut self.store, self.value_digest)?;
        }
        for branch in ancestors.into_iter().rev() {
            let mut children = branch.children;
            children[usize::from(right_at(&key, branch.depth))] = next.summary;
            next = Node::Branch(Branch::from_children(children)?)
                .save(&mut self.store, self.value_digest)?;
        }
        // A storage failure leaves the previous locator in place. Unreferenced
        // immutable writes can be retained without changing either state.
        self.root = Some(next);
        Ok((found.previous, found.proof))
    }

    fn search(&mut self, key: &Digest, mut ancestors: Option<&mut Vec<Branch>>) -> Result<Search> {
        let mut found = Search::default();
        let Some(root) = self.root else {
            return Ok(found);
        };
        let mut summary = root.summary;
        let mut cached = Some(root);
        loop {
            let common = common_depth(key, &summary.key);
            if common < summary.depth {
                found.proof.siblings.push(Sibling {
                    depth: common as u16,
                    hash: summary.hash_at(common + 1),
                });
                found.split = Some((common, summary));
                return Ok(found);
            }
            let stored = match cached.take() {
                Some(root) => root,
                None => StoredNode::load(&mut self.store, summary.address, self.value_digest)?,
            };
            if stored.summary != summary {
                return Err("persistent SMT child does not match its authenticated summary".into());
            }
            match stored.node {
                Node::Leaf { value, .. } => {
                    found.previous = Some(value);
                    return Ok(found);
                }
                Node::Branch(branch) => {
                    let side = usize::from(right_at(key, branch.depth));
                    found.proof.siblings.push(Sibling {
                        depth: branch.depth as u16,
                        hash: branch.hashes[1 - side],
                    });
                    if let Some(ancestors) = &mut ancestors {
                        ancestors.push(branch);
                    }
                    summary = branch.children[side];
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::smt;
    use std::collections::BTreeMap;

    #[derive(Default)]
    struct MemoryStore {
        nodes: BTreeMap<Digest, Vec<u8>>,
        reads: Vec<Digest>,
        writes_left: Option<usize>,
    }

    impl Store for MemoryStore {
        fn load(&mut self, address: Digest) -> Result<Vec<u8>> {
            self.reads.push(address);
            self.nodes
                .get(&address)
                .cloned()
                .ok_or_else(|| "missing node".into())
        }

        fn save(&mut self, address: Digest, encoded: &[u8]) -> Result<()> {
            if let Some(remaining) = &mut self.writes_left {
                if *remaining == 0 {
                    return Err("storage write failed".into());
                }
                *remaining -= 1;
            }
            assert!(encoded.len() <= MAX_NODE_BYTES);
            assert_eq!(node_address(encoded), address);
            if let Some(prior) = self.nodes.insert(address, encoded.into()) {
                assert_eq!(prior, encoded);
            }
            Ok(())
        }
    }

    fn value_digest(raw: RawValue) -> Digest {
        smt::hash(&raw)
    }

    fn key(first: u8) -> Digest {
        let mut key = [17; 32];
        key[0] = first;
        key
    }

    fn new_tree() -> Tree<MemoryStore> {
        Tree::open(
            MemoryStore::default(),
            None,
            smt::empty_root(),
            value_digest,
        )
        .unwrap()
    }

    fn populated() -> (Tree<MemoryStore>, BTreeMap<Digest, Digest>) {
        let mut tree = new_tree();
        let mut expected = BTreeMap::new();
        for index in [0x80, 0x01, 0x81, 0x00] {
            let raw = [index; 8];
            tree.insert(key(index), raw).unwrap();
            expected.insert(key(index), value_digest(raw));
        }
        (tree, expected)
    }

    #[test]
    fn persistent_versions_and_paths_match_the_existing_smt() {
        let mut tree = new_tree();
        let mut values = BTreeMap::new();
        let mut leaves = BTreeMap::new();
        let mut prior_version = None;
        let mut deep = key(0);
        deep[31] ^= 1;
        for (index, key) in [key(0x80), key(0), deep, key(1), key(0)]
            .into_iter()
            .enumerate()
        {
            let raw = [index as u8; 8];
            let prior_proof = smt::prove(&leaves, key);
            let prior_value = values.insert(key, raw);
            let (previous, proof) = tree.insert(key, raw).unwrap();
            assert_eq!((previous, proof), (prior_value, prior_proof));
            leaves.insert(key, value_digest(raw));
            assert_eq!(tree.root(), smt::root(&leaves));
            if index == 2 {
                prior_version = Some((tree.locator(), tree.root(), leaves.clone(), values.clone()));
            }
        }
        for key in [key(0), key(0x80), deep, key(0x82), key(0x40)] {
            assert_eq!(
                tree.prove(key).unwrap(),
                (values.get(&key).copied(), smt::prove(&leaves, key))
            );
        }
        let mut rerun = new_tree();
        for (&key, &value) in values.iter().rev() {
            rerun.insert(key, value).unwrap();
        }
        assert_eq!(rerun.locator(), tree.locator());
        let (prior_locator, prior_root, prior_leaves, prior_values) = prior_version.unwrap();
        let mut earlier =
            Tree::open(tree.into_store(), prior_locator, prior_root, value_digest).unwrap();
        assert_eq!(
            earlier.prove(key(0)).unwrap(),
            (
                prior_values.get(&key(0)).copied(),
                smt::prove(&prior_leaves, key(0))
            )
        );
    }

    #[test]
    fn sorted_seed_writes_only_final_nodes_and_matches_incremental_locator() {
        let (incremental, leaves) = populated();
        let rows = [0x00, 0x01, 0x80, 0x81].map(|index| (key(index), [index; 8]));
        let mut store = MemoryStore::default();
        store.writes_left = Some(2 * rows.len() - 1);
        let mut seeded = Tree::from_sorted(store, &rows, value_digest).unwrap();
        assert_eq!(seeded.locator(), incremental.locator());
        assert_eq!(seeded.root(), smt::root(&leaves));
        assert_eq!(seeded.store.writes_left, Some(0));
        assert_eq!(seeded.store.nodes.len(), 2 * rows.len() - 1);
        assert!(seeded.store.reads.is_empty());
        assert_eq!(
            seeded.prove(key(0)).unwrap(),
            (Some([0; 8]), smt::prove(&leaves, key(0)))
        );
        let empty = Tree::from_sorted(MemoryStore::default(), &[], value_digest).unwrap();
        assert_eq!(empty.locator(), None);
        assert!(empty.store.nodes.is_empty());
        for malformed in [[rows[1], rows[0]], [rows[0], rows[0]]] {
            let mut store = MemoryStore::default();
            store.writes_left = Some(0);
            assert!(matches!(Tree::from_sorted(store, &malformed, value_digest),
                             Err(reason) if reason.contains("unique ascending keys")));
        }
    }

    #[test]
    fn opening_and_touching_a_branch_does_not_read_siblings() {
        let (tree, mut leaves) = populated();
        let locator = tree.locator().unwrap();
        let root = tree.root();
        let Node::Branch(branch) = tree.root.unwrap().node else {
            panic!("expected root branch")
        };
        let right = branch.children[1].address;
        let mut store = tree.into_store();
        store.nodes.insert(right, vec![0]);
        store.reads.clear();
        let mut restored = Tree::open(store, Some(locator), root, value_digest).unwrap();
        assert_eq!(restored.store.reads, [locator]);
        let left = key(1);
        let missing = key(2);
        assert_eq!(restored.prove(left).unwrap().1, smt::prove(&leaves, left));
        assert_eq!(
            restored.prove(missing).unwrap().1,
            smt::prove(&leaves, missing)
        );
        assert_eq!(
            restored.insert(left, [9; 8]).unwrap().1,
            smt::prove(&leaves, left)
        );
        leaves.insert(left, value_digest([9; 8]));
        assert_eq!(restored.root(), smt::root(&leaves));
        assert!(!restored.store.reads.contains(&right));
        let check_root = restored.root();
        let check_locator = restored.locator();
        assert!(restored
            .prove(key(0x80))
            .unwrap_err()
            .contains("content address"));
        assert!(restored.insert(key(0x81), [3; 8]).is_err());
        assert_eq!(
            (restored.root(), restored.locator()),
            (check_root, check_locator)
        );
    }

    #[test]
    fn touched_valid_content_must_match_the_authenticated_summary() {
        let (tree, leaves) = populated();
        let root = tree.root();
        let Node::Branch(mut branch) = tree.root.unwrap().node else {
            panic!("expected root branch")
        };
        let mut store = tree.into_store();
        let substitute = Node::Leaf {
            key: key(0),
            value: [99; 8],
        }
        .save(&mut store, value_digest)
        .unwrap();
        branch.children[0].address = substitute.summary.address;
        let locator = Node::Branch(branch)
            .save(&mut store, value_digest)
            .unwrap()
            .summary
            .address;
        let mut reopened = Tree::open(store, Some(locator), root, value_digest).unwrap();
        assert_eq!(
            reopened.prove(key(0x80)).unwrap().1,
            smt::prove(&leaves, key(0x80))
        );
        assert!(reopened
            .prove(key(0))
            .unwrap_err()
            .contains("authenticated summary"));
    }

    #[test]
    fn malformed_root_and_failed_write_cannot_change_the_verified_tree() {
        let (mut tree, leaves) = populated();
        let root = tree.root();
        let locator = tree.locator();
        tree.store.writes_left = Some(1);
        assert_eq!(
            tree.insert(key(3), [90; 8]).unwrap_err(),
            "storage write failed"
        );
        assert_eq!((tree.root(), tree.locator()), (root, locator));
        assert_eq!(
            tree.prove(key(3)).unwrap(),
            (None, smt::prove(&leaves, key(3)))
        );
        let mut store = tree.into_store();
        let mut malformed = store.nodes[&locator.unwrap()].clone();
        malformed[1] += 1;
        let wrong_address = node_address(&malformed);
        store.nodes.insert(wrong_address, malformed);
        assert!(Tree::open(store, Some(wrong_address), root, value_digest).is_err());
        assert!(Tree::open(MemoryStore::default(), None, root, value_digest).is_err());
    }
}
