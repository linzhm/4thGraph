"""Rebuild a verifier from literal bytes and two streams of insertions."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cached_property
from heapq import heappop, heappush

from shared.script import asm, number, push
from shared_template_codec import MAX_FRAGMENT_BYTES, START, prefix_matches, quote_repeated


SECTION = asm("OP_3 OP_SPLIT OP_SWAP OP_BIN2NUM OP_SPLIT")
READ_PHRASE = asm("OP_2 OP_SPLIT OP_SWAP OP_BIN2NUM OP_SPLIT")
INSERT_PHRASE = asm(
    "OP_5 OP_SPLIT OP_TOALTSTACK OP_3 OP_SPLIT OP_BIN2NUM OP_PICK "
    "OP_SWAP OP_BIN2NUM OP_ROT OP_SWAP OP_SPLIT OP_ROT OP_SWAP OP_CAT OP_CAT OP_FROMALTSTACK"
)
INSERT_COPY = asm(
    "OP_8 OP_SPLIT OP_TOALTSTACK OP_3 OP_SPLIT OP_SWAP OP_BIN2NUM "
    "OP_ROT OP_SWAP OP_SPLIT OP_TOALTSTACK OP_SWAP "
    "OP_3 OP_SPLIT OP_BIN2NUM OP_SWAP OP_BIN2NUM "
    "OP_2 OP_PICK OP_SWAP OP_SPLIT OP_NIP OP_SWAP OP_SPLIT OP_DROP OP_CAT "
    "OP_FROMALTSTACK OP_CAT OP_FROMALTSTACK"
)
END = asm("OP_0 OP_EQUALVERIFY")
PHRASE_PRICE = len(INSERT_PHRASE) + 5
COPY_PRICE = len(INSERT_COPY) + 8


@dataclass(frozen=True)
class InsertTemplate:
    data: bytes
    phrases: int
    phrase_inserts: int
    copies: int

    @cached_property
    def decoder(self):
        """Store the decoder as fixed pieces and repeated instructions."""
        if not self.phrases:
            return ((START, 1), (INSERT_COPY, self.copies), (END, 1))
        return (
            (START + SECTION + asm("OP_TOALTSTACK"), 1),
            (READ_PHRASE, self.phrases),
            (END + number(self.phrases) + asm("OP_ROLL OP_FROMALTSTACK")
             + SECTION + asm("OP_TOALTSTACK"), 1),
            (INSERT_PHRASE, self.phrase_inserts),
            (END + asm("OP_TOALTSTACK"), 1),
            (asm("OP_2DROP"), self.phrases // 2),
            (asm("OP_DROP"), self.phrases % 2),
            (asm("OP_FROMALTSTACK OP_FROMALTSTACK"), 1),
            (INSERT_COPY, self.copies),
            (END, 1),
        )

    @cached_property
    def program(self):
        return push(self.data) + b"".join(part * count for part, count in self.decoder)

    @cached_property
    def quote_decoder(self):
        pieces = (push(part) if count == 1 else quote_repeated(part, count)
                  for part, count in self.decoder if count)
        return next(pieces) + b"".join(piece + asm("OP_CAT") for piece in pieces)


def _choose(raw, candidates, phrases):
    """Minimize serialized bytes for the eligible copies and fixed dictionary."""
    by_prefix = defaultdict(list)
    for phrase in phrases:
        by_prefix[phrase[:16]].append(phrase)
    copies = []
    phrase_ends = {}
    costs = [0]
    parents = [None]
    for start, (source, width) in enumerate(candidates):
        end = start + 1
        if width > COPY_PRICE:
            heappush(copies, (costs[start] + COPY_PRICE, -(start + width), start, source))
        while copies and -copies[0][1] < end:
            heappop(copies)
        for phrase in by_prefix.get(raw[start:start + 16], ()):
            if raw.startswith(phrase, start):
                phrase_end = start + len(phrase)
                price = costs[start] + PHRASE_PRICE
                if phrase_end not in phrase_ends or price < phrase_ends[phrase_end][0]:
                    phrase_ends[phrase_end] = price, start, phrase
        cost, parent = costs[-1] + 1, None
        if copies and copies[0][0] < cost:
            cost, _, beginning, source = copies[0]
            parent = beginning, source
        choice = phrase_ends.pop(end, None)
        if choice is not None and choice[0] < cost:
            cost, beginning, phrase = choice
            parent = beginning, phrase
        costs.append(cost)
        parents.append(parent)
    references = []
    end = len(raw)
    while end:
        parent = parents[end]
        if parent is None:
            end -= 1
            continue
        beginning, source = parent
        references.append((beginning, source, end - beginning))
        end = beginning
    return tuple(reversed(references))


def _frame(payload):
    if len(payload) >= 1 << 23:
        raise ValueError("template section exceeds the positive three-byte length")
    return len(payload).to_bytes(3, "little") + payload


def _serialize(raw, references):
    words = sorted({source for _, source, _ in references if isinstance(source, bytes)})
    if len(words) + 1 > MAX_FRAGMENT_BYTES:
        raise ValueError("template dictionary index exceeds the positive two-byte range")
    lookup = {word: len(words) - i + 1 for i, word in enumerate(words)}
    dictionary = b"".join(len(word).to_bytes(2, "little") + word for word in words)
    literals = bytearray()
    phrases = []
    copies = []
    cursor = missing = 0
    for destination, source, width in references:
        literals.extend(raw[cursor:destination])
        cursor = destination + width
        if isinstance(source, bytes):
            # Run dictionary insertions before the holes left by prefix copies.
            phrases.append((destination - missing).to_bytes(3, "little")
                           + lookup[source].to_bytes(2, "little"))
        else:
            copies.append(destination.to_bytes(3, "little") + source.to_bytes(3, "little")
                          + width.to_bytes(2, "little"))
            missing += width
    literals.extend(raw[cursor:])
    data = _frame(bytes(literals))
    if words:
        data += _frame(dictionary) + _frame(b"".join(phrases))
    data += b"".join(copies)
    return InsertTemplate(data, len(words), len(phrases), len(copies))


def encode_insert(raw):
    if not raw or len(raw) >= 1 << 23:
        raise ValueError("unsupported template size")
    candidates = tuple(prefix_matches(raw))
    copies = _choose(raw, candidates, ())
    counts = Counter(raw[start:start + width] for start, _, width in copies)
    # Nominate repeated phrases by their reuse savings. The second pass can
    # insert a phrase at its first occurrence as well as at later matches.
    phrases = tuple(sorted(word for word, count in counts.items()
                           if (COPY_PRICE - PHRASE_PRICE) * count > len(word)))
    candidates = (_serialize(raw, copies), _serialize(raw, _choose(raw, candidates, phrases)))
    return min(candidates, key=lambda template: len(template.program))
