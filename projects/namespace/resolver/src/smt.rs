use std::collections::BTreeMap;
use std::sync::OnceLock;

use serde::{Deserialize, Serialize};
use sha2::{Digest as _, Sha256};

#[cfg(not(any(target_arch = "wasm32", target_os = "zkvm")))]
pub(crate) mod persistent;

pub type Digest = [u8; 32];
pub(crate) type HashFn = fn(&[u8]) -> Digest;

const KEY_BITS: usize = 256;

type Leaf = (Digest, Digest);
type EmptyNodes = [Digest; KEY_BITS + 1];

#[derive(Clone, Debug, Default, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Proof {
    pub siblings: Vec<Sibling>,
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Sibling {
    /// Parent depth, starting at zero for the root. Empty siblings are omitted.
    pub depth: u16,
    pub hash: Digest,
}

pub fn hash(data: &[u8]) -> Digest {
    Sha256::digest(data).into()
}

fn hash_leaf(key: &Digest, value: &Digest) -> Digest {
    hash_leaf_with(hash, key, value)
}

fn hash_leaf_with(digest: HashFn, key: &Digest, value: &Digest) -> Digest {
    let mut data = [1; 65];
    data[1..33].copy_from_slice(key);
    data[33..].copy_from_slice(value);
    digest(&data)
}

fn hash_branch(left: &Digest, right: &Digest) -> Digest {
    hash_branch_with(hash, left, right)
}

fn hash_branch_with(digest: HashFn, left: &Digest, right: &Digest) -> Digest {
    let mut data = [2; 65];
    data[1..33].copy_from_slice(left);
    data[33..].copy_from_slice(right);
    digest(&data)
}

fn empty_nodes() -> &'static EmptyNodes {
    &Hashing::native().empty
}

fn right_at(key: &Digest, depth: usize) -> bool {
    key[depth / 8] & (0x80 >> (depth % 8)) != 0
}

fn hash_parent(key: &Digest, depth: usize, child: &Digest, sibling: &Digest) -> Digest {
    hash_parent_with(hash, key, depth, child, sibling)
}

fn hash_parent_with(
    digest: HashFn,
    key: &Digest,
    depth: usize,
    child: &Digest,
    sibling: &Digest,
) -> Digest {
    if right_at(key, depth) {
        hash_branch_with(digest, sibling, child)
    } else {
        hash_branch_with(digest, child, sibling)
    }
}

fn split(leaves: &[Leaf], depth: usize) -> (&[Leaf], &[Leaf]) {
    // Each slice is sorted and shares a common prefix through this depth.
    let pivot = leaves.partition_point(|(key, _)| !right_at(key, depth));
    leaves.split_at(pivot)
}

fn subtree(leaves: &[Leaf], depth: usize, empty: &EmptyNodes) -> Digest {
    if leaves.is_empty() {
        return empty[depth];
    }
    if depth == KEY_BITS {
        debug_assert_eq!(leaves.len(), 1);
        let (key, value) = &leaves[0];
        return hash_leaf(key, value);
    }
    let (left, right) = split(leaves, depth);
    hash_branch(
        &subtree(left, depth + 1, empty),
        &subtree(right, depth + 1, empty),
    )
}

/// Commits to all key/value digests in the map using most-significant-bit-first paths.
pub fn root(leaves: &BTreeMap<Digest, Digest>) -> Digest {
    let sorted: Vec<_> = leaves.iter().map(|(&key, &value)| (key, value)).collect();
    subtree(&sorted, 0, empty_nodes())
}

/// Both membership and absence use the same sparse proof format.
pub fn prove(leaves: &BTreeMap<Digest, Digest>, key: Digest) -> Proof {
    let sorted: Vec<_> = leaves.iter().map(|(&key, &value)| (key, value)).collect();
    let empty = empty_nodes();
    let mut path = sorted.as_slice();
    let mut proof = Proof::default();
    for depth in 0..KEY_BITS {
        if path.is_empty() {
            break;
        }
        let (left, right) = split(path, depth);
        let (next, sibling) = if right_at(&key, depth) {
            (right, left)
        } else {
            (left, right)
        };
        if !sibling.is_empty() {
            proof.siblings.push(Sibling {
                depth: depth as u16,
                hash: subtree(sibling, depth + 1, empty),
            });
        }
        path = next;
    }
    proof
}

/// Build the shared root and all requested paths in one traversal.
pub(crate) fn root_and_prove(
    leaves: &BTreeMap<Digest, Digest>,
    keys: &[Digest],
) -> (Digest, Vec<Proof>) {
    let sorted: Vec<_> = leaves.iter().map(|(&key, &value)| (key, value)).collect();
    let mut queries: Vec<_> = keys.iter().copied().zip(0..keys.len()).collect();
    queries.sort_unstable();
    let mut proofs = vec![Proof::default(); keys.len()];
    let root = batch_subtree(&sorted, &queries, 0, empty_nodes(), &mut proofs);
    for proof in &mut proofs {
        proof.siblings.reverse();
    }
    (root, proofs)
}

fn batch_subtree(
    leaves: &[Leaf],
    queries: &[(Digest, usize)],
    depth: usize,
    empty: &EmptyNodes,
    proofs: &mut [Proof],
) -> Digest {
    if leaves.is_empty() || queries.is_empty() || depth == KEY_BITS {
        return subtree(leaves, depth, empty);
    }
    let (left_leaves, right_leaves) = split(leaves, depth);
    let pivot = queries.partition_point(|(key, _)| !right_at(key, depth));
    let (left_queries, right_queries) = queries.split_at(pivot);
    let left = batch_subtree(left_leaves, left_queries, depth + 1, empty, proofs);
    let right = batch_subtree(right_leaves, right_queries, depth + 1, empty, proofs);
    for (sibling, group) in [(left, right_queries), (right, left_queries)] {
        if sibling != empty[depth + 1] {
            for &(_, index) in group {
                proofs[index].siblings.push(Sibling {
                    depth: depth as u16,
                    hash: sibling,
                });
            }
        }
    }
    hash_branch(&left, &right)
}

fn canonical(proof: &Proof, empty: &EmptyNodes) -> bool {
    if proof.siblings.len() > KEY_BITS {
        return false;
    }
    let mut previous_depth = None;
    for node in &proof.siblings {
        let depth = usize::from(node.depth);
        if depth >= KEY_BITS
            || previous_depth.is_some_and(|previous| previous >= depth)
            || node.hash == empty[depth + 1]
        {
            return false;
        }
        previous_depth = Some(depth);
    }
    true
}

fn fold_path(hashing: &Hashing, key: Digest, value: Option<Digest>, proof: &Proof) -> Digest {
    let empty = &hashing.empty;
    let mut nodes = proof.siblings.iter().rev().peekable();
    let (mut current, start) = match value {
        Some(value) => (hash_leaf_with(hashing.digest, &key, &value), KEY_BITS),
        None => {
            // Canonical siblings are ordered. Below the deepest sibling, the
            // absent leaf and all siblings form the precomputed empty subtree.
            let start = proof
                .siblings
                .last()
                .map_or(0, |node| usize::from(node.depth) + 1);
            (empty[start], start)
        }
    };
    for depth in (0..start).rev() {
        let sibling = match nodes.peek() {
            Some(node) if usize::from(node.depth) == depth => {
                let sibling = &node.hash;
                nodes.next();
                sibling
            }
            _ => &empty[depth + 1],
        };
        let empty_child = empty[depth + 1];
        current = if current == empty_child && *sibling == empty_child {
            empty[depth]
        } else {
            hash_parent_with(hashing.digest, &key, depth, &current, sibling)
        };
    }
    current
}

pub fn verify(root: Digest, key: Digest, value: Option<Digest>, proof: &Proof) -> bool {
    Hashing::native().verify(root, key, value, proof)
}

pub(crate) fn empty_root() -> Digest {
    empty_nodes()[0]
}

pub(crate) struct Hashing {
    pub(crate) digest: HashFn,
    empty: EmptyNodes,
}

impl Hashing {
    pub(crate) fn new(digest: HashFn) -> Self {
        let mut empty = [[0; 32]; KEY_BITS + 1];
        empty[KEY_BITS] = digest(&[0]);
        for depth in (0..KEY_BITS).rev() {
            let child = &empty[depth + 1];
            empty[depth] = hash_branch_with(digest, child, child);
        }
        Self { digest, empty }
    }

    pub(crate) fn native() -> &'static Self {
        static HASHING: OnceLock<Hashing> = OnceLock::new();
        HASHING.get_or_init(|| Self::new(hash))
    }

    pub(crate) fn empty_root(&self) -> Digest {
        self.empty[0]
    }

    pub(crate) fn verify(&self, root: Digest, key: Digest, value: Option<Digest>, proof: &Proof) -> bool {
        canonical(proof, &self.empty) && fold_path(self, key, value, proof) == root
    }

    pub(crate) fn replace(
        &self,
        root: Digest,
        key: Digest,
        previous: Option<Digest>,
        next: Digest,
        proof: &Proof,
    ) -> Option<Digest> {
        self.verify(root, key, previous, proof)
            .then(|| fold_path(self, key, Some(next), proof))
    }
}

/// An insertion-only witness builder. Unary paths are implicit, leaving at most
/// one branch node per inserted leaf. Each node caches its hash at its depth.
#[derive(Default)]
pub(crate) struct WitnessTree {
    root: Option<Node>,
}

impl WitnessTree {
    pub(crate) fn insert(&mut self, key: Digest, value: Digest) -> Proof {
        let mut proof = Proof::default();
        self.store(key, value, Some(&mut proof));
        proof
    }

    #[cfg(not(target_arch = "wasm32"))]
    pub(crate) fn set(&mut self, key: Digest, value: Digest) {
        self.store(key, value, None);
    }

    fn store(&mut self, key: Digest, value: Digest, proof: Option<&mut Proof>) {
        let hash = hash_leaf(&key, &value);
        match self.root {
            Some(ref mut root) => root.insert(key, hash, proof),
            None => self.root = Some(Node::leaf(key, hash)),
        }
    }

    #[cfg(not(target_arch = "wasm32"))]
    pub(crate) fn prove(&self, key: Digest) -> Proof {
        let mut proof = Proof::default();
        if let Some(root) = &self.root {
            root.prove(&key, &mut proof);
        }
        proof
    }

    pub(crate) fn root(&self) -> Digest {
        self.root
            .as_ref()
            .map_or_else(empty_root, |node| node.hash_at(0))
    }
}

struct Node {
    // The first `depth` bits identify the compressed prefix. Remaining bits
    // can be taken from any key in this subtree.
    key: Digest,
    depth: usize,
    hash: Digest,
    branch: Option<Box<Branch>>,
}

struct Branch {
    children: [Node; 2],
    /// Child hashes at parent depth + 1, including each compressed unary path.
    hashes: [Digest; 2],
}

impl Node {
    fn leaf(key: Digest, hash: Digest) -> Self {
        Self {
            key,
            depth: KEY_BITS,
            hash,
            branch: None,
        }
    }

    fn hash_at(&self, depth: usize) -> Digest {
        let mut hash = self.hash;
        let empty = empty_nodes();
        for parent in (depth..self.depth).rev() {
            hash = hash_parent(&self.key, parent, &hash, &empty[parent + 1]);
        }
        hash
    }

    fn common_depth(&self, key: &Digest) -> usize {
        key.iter()
            .zip(&self.key)
            .enumerate()
            .find_map(|(index, (&incoming, &existing))| {
                let diff = incoming ^ existing;
                (diff != 0).then(|| index * 8 + diff.leading_zeros() as usize)
            })
            .unwrap_or(KEY_BITS)
    }

    #[cfg(not(target_arch = "wasm32"))]
    fn prove(&self, key: &Digest, proof: &mut Proof) {
        let common = self.common_depth(key);
        if common < self.depth {
            proof.siblings.push(Sibling {
                depth: common as u16,
                hash: self.hash_at(common + 1),
            });
        } else if let Some(branch) = &self.branch {
            let side = usize::from(right_at(key, self.depth));
            proof.siblings.push(Sibling {
                depth: self.depth as u16,
                hash: branch.hashes[1 - side],
            });
            branch.children[side].prove(key, proof);
        }
    }

    fn insert(&mut self, key: Digest, hash: Digest, mut proof: Option<&mut Proof>) {
        let common = self.common_depth(&key);
        if common < self.depth {
            let child_depth = common + 1;
            let sibling = self.hash_at(child_depth);
            if let Some(proof) = proof {
                proof.siblings.push(Sibling {
                    depth: common as u16,
                    hash: sibling,
                });
            }
            let leaf = Self::leaf(key, hash);
            let leaf_hash = leaf.hash_at(child_depth);
            let old = std::mem::replace(self, Self::leaf(key, hash));
            self.depth = common;
            self.hash = hash_parent(&key, common, &leaf_hash, &sibling);
            self.branch = Some(Box::new(if right_at(&key, common) {
                Branch {
                    children: [old, leaf],
                    hashes: [sibling, leaf_hash],
                }
            } else {
                Branch {
                    children: [leaf, old],
                    hashes: [leaf_hash, sibling],
                }
            }));
        } else if let Some(branch) = &mut self.branch {
            let side = usize::from(right_at(&key, self.depth));
            if let Some(proof) = &mut proof {
                proof.siblings.push(Sibling {
                    depth: self.depth as u16,
                    hash: branch.hashes[1 - side],
                });
            }
            let changed = &mut branch.children[side];
            changed.insert(key, hash, proof);
            branch.hashes[side] = changed.hash_at(self.depth + 1);
            self.hash = hash_branch(&branch.hashes[0], &branch.hashes[1]);
        } else {
            self.hash = hash;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn roots_match_independent_hash_vectors() {
        let leaves = BTreeMap::from([([0; 32], [42; 32])]);
        let to_hex = |value: Digest| {
            value
                .iter()
                .map(|byte| format!("{byte:02x}"))
                .collect::<String>()
        };

        // Derived independently by folding a leftmost leaf and the empty path.
        assert_eq!(
            to_hex(root(&leaves)),
            "fbb44fe200c28e04837ccca2cd291a83e689e64a4cff07313a216d68bb6af91e"
        );
        assert_eq!(
            to_hex(root(&BTreeMap::new())),
            "e9fbf966ccdff764594a5e199e6aea0cc36034b46c8057cc3df88a088c20101a"
        );
    }

    #[test]
    fn empty_tree_proves_only_absence() {
        let leaves = BTreeMap::new();
        let key = [7; 32];
        let proof = prove(&leaves, key);

        assert!(proof.siblings.is_empty());
        assert!(verify(root(&leaves), key, None, &proof));
        assert!(!verify(root(&leaves), key, Some([0; 32]), &proof));
    }

    #[test]
    fn batch_paths_match_individual_paths_in_request_order() {
        let left = [1; 32];
        let right = [255; 32];
        let absent = [2; 32];
        let leaves = BTreeMap::from([(left, [3; 32]), (right, [4; 32])]);
        let queries = [right, absent, left, absent];
        let (shared_root, paths) = root_and_prove(&leaves, &queries);
        assert_eq!(shared_root, root(&leaves));
        for (path, key) in paths.iter().zip(queries) {
            assert_eq!(*path, prove(&leaves, key));
        }
    }

    #[test]
    fn incremental_paths_and_roots_match_batch_commitments() {
        let mut last_bit = [0; 32];
        last_bit[31] = 1;
        let mut middle_bit = [0; 32];
        middle_bit[15] = 1;
        let mut keys = vec![[0; 32], [255; 32], last_bit, middle_bit];
        keys.extend((0_u8..64).map(|byte| hash(&[byte])));
        keys.extend([middle_bit, [0; 32], [255; 32]]);

        let mut tree = WitnessTree::default();
        let mut leaves = BTreeMap::new();
        let hashing = Hashing::native();
        for (index, key) in keys.into_iter().enumerate() {
            let next = hash(&index.to_le_bytes());
            let prior_root = root(&leaves);
            let expected_path = prove(&leaves, key);
            let path = tree.insert(key, next);
            assert_eq!(path, expected_path);
            let previous = leaves.insert(key, next);
            let expected_root = root(&leaves);
            assert_eq!(tree.root(), expected_root);
            assert_eq!(
                hashing.replace(prior_root, key, previous, next, &path),
                Some(expected_root)
            );
            assert_eq!(hashing.replace([0; 32], key, previous, next, &path), None);
        }
    }

    #[test]
    fn paths_bind_key_value_and_root() {
        let key = [0; 32];
        let mut near = key;
        near[31] = 1;
        let mut far = key;
        far[0] = 0x80;
        let leaves = BTreeMap::from([(far, [3; 32]), (key, [1; 32]), (near, [2; 32])]);
        let commitment = root(&leaves);
        let proof = prove(&leaves, key);

        assert_eq!(
            proof
                .siblings
                .iter()
                .map(|node| node.depth)
                .collect::<Vec<_>>(),
            [0, 255]
        );
        for (&member, &value) in &leaves {
            assert!(verify(
                commitment,
                member,
                Some(value),
                &prove(&leaves, member)
            ));
        }
        assert!(!verify(commitment, near, Some([1; 32]), &proof));
        assert!(!verify(commitment, key, Some([2; 32]), &proof));
        assert!(!verify([0; 32], key, Some([1; 32]), &proof));
        assert!(!verify(commitment, key, None, &proof));

        let mut missing = near;
        missing[31] = 2;
        let missing_proof = prove(&leaves, missing);
        assert!(verify(commitment, missing, None, &missing_proof));
        assert!(!verify(commitment, missing, Some([2; 32]), &missing_proof));
    }

    #[test]
    fn rejects_noncanonical_sibling_paths() {
        let leaves = BTreeMap::from([([0; 32], [1; 32]), ([255; 32], [2; 32])]);
        let key = [0; 32];
        let commitment = root(&leaves);
        let value = Some([1; 32]);
        let proof = prove(&leaves, key);
        let sibling = proof.siblings[0].clone();

        let duplicate = Proof {
            siblings: vec![sibling.clone(), sibling.clone()],
        };
        assert!(!verify(commitment, key, value, &duplicate));

        let explicit_empty = Sibling {
            depth: 1,
            hash: empty_nodes()[2],
        };
        let empty = Proof {
            siblings: vec![sibling.clone(), explicit_empty],
        };
        assert!(!verify(commitment, key, value, &empty));

        let out_of_order = Proof {
            siblings: vec![
                Sibling {
                    depth: 2,
                    hash: [3; 32],
                },
                sibling.clone(),
            ],
        };
        assert!(!verify(commitment, key, value, &out_of_order));

        let over_depth = Proof {
            siblings: vec![
                sibling,
                Sibling {
                    depth: 256,
                    hash: [0; 32],
                },
            ],
        };
        assert!(!verify(commitment, key, value, &over_depth));
    }
}
