"""Emit already ordered stack operations into Bitcoin Script."""

from collections import Counter

from fourthgraph.bsv.script import asm, number


COMMUTATIVE = frozenset(map(asm, ("OP_ADD", "OP_MUL", "OP_MIN", "OP_MAX", "OP_NUMEQUAL", "OP_EQUAL")))
VERIFY = asm("OP_VERIFY")
SINGLE_BYTE_NUMBERS = frozenset(number(value) for value in range(-1, 17))
# These pairs have the same pass/fail behavior in Genesis and Chronicle.
VERIFY_FORMS = {
    asm("OP_EQUAL"): asm("OP_EQUALVERIFY"),
    asm("OP_CHECKSIG"): asm("OP_CHECKSIGVERIFY"),
}
NUMERIC_VERIFY_FORMS = VERIFY_FORMS | {asm("OP_NUMEQUAL"): asm("OP_NUMEQUALVERIFY")}


def fuse_verifications(steps, uses, forms=VERIFY_FORMS):
    fused = []
    for script, args, results in steps:
        if script == VERIFY and len(args) == 1 and not results and fused:
            previous, operands, flag = fused[-1]
            if flag == args and uses[args[0]] == 1 and previous in forms:
                fused[-1] = (forms[previous], operands, ())
                continue
        fused.append((script, args, results))
    return fused


def emit_steps(inputs, steps, returns, *, last_use=True, compact=False, trim_suffix=False, group_operands=False,
               commutative=COMMUTATIVE, numeric_verify=False):
    """Schedule already ordered operations with any number of results."""
    uses = use_counts(steps, returns)
    literals = {}
    if compact and last_use:
        returned = set(returns)
        # These pushes cost at most as much as copying one stack item.
        literals = {results[0]: script for script, args, results in steps
                    if not args and len(results) == 1 and script in SINGLE_BYTE_NUMBERS
                    and results[0] not in returned}
    stack = Layout(inputs, uses, literals=literals, commutative=commutative)
    forms = NUMERIC_VERIFY_FORMS if numeric_verify else VERIFY_FORMS
    return emit_layout(stack, fuse_verifications(steps, uses, forms), returns, last_use=last_use,
                       compact=compact, trim_suffix=trim_suffix, group_operands=group_operands)


def use_counts(steps, returns=()):
    uses = Counter(returns)
    uses.update(arg for _, args, _ in steps for arg in args)
    return uses


def emit_layout(stack, steps, returns, *, last_use, compact, trim_suffix=False, group_operands=False, trace=None):
    """Emit the prepared steps from a concrete stack layout.

    Either ordered operations or single-result graph definitions may arrive
    here. A graph trace records the staged operands and the exact emitted span.
    """
    if trace is not None:
        trace.update(order="source", last_use=last_use, compact=compact,
                     inputs=[value.slot for value in stack.slots], returns=[value.slot for value in returns],
                     steps=[])
    for script, args, results in steps:
        if stack.literals and not args and len(results) == 1 and results[0] in stack.literals:
            continue
        record = None
        if trace is not None:
            value, = results
            record = {"slot": value.slot, "args": [value.slot for value in args],
                      "offset": len(stack.code), "before": [value.slot for value in stack.slots]}
        stack.execute(script, args, results, last_use=last_use, compact=compact, trace=record,
                      group_operands=group_operands)
        if record is not None:
            record.update(bytes=len(stack.code) - record["offset"], after=[value.slot for value in stack.slots])
            trace["steps"].append(record)
    offset = len(stack.code)
    before = [value.slot for value in stack.slots] if trace is not None else None
    code = stack.finish(returns, last_use=last_use, trim_suffix=trim_suffix)
    if trace is not None:
        trace["finish"] = {"offset": offset, "bytes": len(code) - offset, "before": before,
                           "after": [value.slot for value in stack.slots]}
    return code


class Layout:
    def __init__(self, inputs, uses, *, literals=None, commutative=COMMUTATIVE):
        self.slots = list(inputs)
        self.uses = uses
        self.literals = literals
        self.commutative = commutative
        self.code = bytearray()

    def execute(self, script, args, results, *, last_use, compact, trace=None, group_operands=False):
        preserved = {}
        if group_operands and last_use:
            # A result with an operand's slot ID returns that value unchanged.
            # It may move into the call even if later instructions need it again.
            preserved = {slot: self.uses[slot] - count for slot, count in Counter(args).items() if slot in results}
            self.uses.subtract(preserved)
        if compact and last_use and args and (group_operands or len(args) <= 2):
            self.arrange(args, commutative=script in self.commutative, group_operands=group_operands)
        else:
            for staged, operand in enumerate(args):
                self.access(operand, staged, last_use=last_use)
        if trace is not None:
            trace["operation_offset"] = len(self.code)
            trace["operands"] = [value.slot for value in self.slots[-len(args):]] if args else []
        if args:
            del self.slots[-len(args):]
        self.code.extend(script)
        self.slots.extend(results)
        self.uses.update(preserved)

    def finish(self, returns, *, last_use, trim_suffix=False):
        if tuple(self.slots) != tuple(returns):
            shorter = self.remove_dead_slots(returns) if trim_suffix else None
            start = len(self.code)
            for staged, result in enumerate(returns):
                self.access(result, staged, last_use=last_use)
            for _ in range(len(self.slots) - len(returns)):
                self.discard(len(returns))
            if shorter is not None and len(shorter) < len(self.code) - start:
                self.code[start:] = shorter
        return bytes(self.code)

    def remove_dead_slots(self, returns):
        """Preserve live values that already occur in return order."""
        wanted = set(returns)
        if tuple(slot for slot in self.slots if slot in wanted) != tuple(returns):
            return None
        first_live = next((index for index, slot in enumerate(self.slots) if slot in wanted), len(self.slots))
        if tuple(self.slots[first_live:]) == tuple(returns):
            # Park the live suffix above the caller's altstack and restore it in order.
            direct = asm("OP_2DROP") * (first_live // 2) + asm("OP_DROP") * (first_live % 2)
            return asm("OP_TOALTSTACK") * len(returns) + direct + asm("OP_FROMALTSTACK") * len(returns)
        candidate = Layout(self.slots, Counter())
        for index in range(len(self.slots) - 1, -1, -1):
            if self.slots[index] not in wanted:
                candidate.discard(len(candidate.slots) - index - 1)
        return candidate.code

    def access(self, value, staged, *, last_use):
        if self.literals and value in self.literals:
            self.code.extend(self.literals[value])
            self.uses[value] -= 1
            self.slots.append(value)
            return
        # Operands already brought to the top are consumed by the instruction.
        # They cannot be reused as the original slot of another operand.
        ready = len(self.slots) - staged
        for index in range(ready - 1, -1, -1):
            if self.slots[index] == value:
                break
        else:
            raise ValueError("operand has no unstaged stack slot")
        depth = len(self.slots) - index - 1
        self.uses[value] -= 1
        if self.uses[value] == 0 and last_use:
            self.move(depth)
        else:
            self.copy(depth)
        self.slots.append(value)

    def arrange(self, args, *, commutative=False, group_operands=False):
        if len(args) == 2:
            left, right = args
            if self.uses[left] == 1 and self.uses[right] > 1 and self.slots[-2:] == [left, right]:
                # TUCK preserves the live right operand below the ordered
                # pair. The operation consumes the other two slots.
                self.slots.insert(len(self.slots) - 2, right)
                self.uses.subtract(args)
                self.code.extend(asm("OP_TUCK"))
                return
        # Try reusing a suffix in place only when consuming those slots
        # accounts for every remaining use of the staged values.
        orders = (args, args[::-1]) if commutative and len(args) == 2 and args[0] != args[1] else (args,)
        candidates = []
        # Trying an operand arrangement only consumes these operands. Copying
        # the full liveness table for each attempt makes large kernels
        # quadratic in the number of operations.
        uses = Counter({operand: self.uses[operand] for operand in args})
        for order in orders:
            if group_operands and len(order) > 2:
                grouped = Layout(self.slots, uses.copy(), literals=self.literals)
                staged = 0
                while staged < len(order):
                    count = grouped.stage_group(order, staged)
                    if not count:
                        grouped.access(order[staged], staged, last_use=True)
                    staged += count or 1
                candidates.append(grouped)
            for staged in range(len(order) + 1):
                prefix = order[:staged]
                if staged and (tuple(self.slots[-staged:]) != prefix
                               or any(self.uses[value] != count for value, count in Counter(prefix).items())):
                    continue
                candidate = Layout(self.slots, uses.copy(), literals=self.literals)
                candidate.uses.subtract(prefix)
                for index in range(staged, len(order)):
                    candidate.access(order[index], index, last_use=True)
                candidates.append(candidate)
            if len(order) == 2:
                paired = self.pair(order, uses)
                if paired is not None:
                    candidates.append(paired)
        best = min(candidates, key=lambda candidate: len(candidate.code))
        self.slots = best.slots
        for operand in uses:
            self.uses[operand] = best.uses[operand]
        self.code.extend(best.code)

    def stage_group(self, order, staged):
        """Stage a native copy or move of adjacent values wholly outside the staged suffix."""
        groups = ((3, 0, False, "OP_3DUP"), (2, 0, False, "OP_2DUP"), (2, 2, False, "OP_2OVER"),
                  (2, 2, True, "OP_2SWAP"), (2, 4, True, "OP_2ROT"))
        for count, depth, moves, opcode in groups:
            start = len(self.slots) - depth - count
            if depth < staged or start < 0 or len(order) - staged < count:
                continue
            requested = order[staged:staged + count]
            if tuple(self.slots[start:start + count]) != requested:
                continue
            uses = Counter(requested)
            if moves:
                if any(self.uses[value] != needed for value, needed in uses.items()):
                    continue
                del self.slots[start:start + count]
            elif any(self.uses[value] <= needed for value, needed in uses.items()):
                continue
            self.uses.subtract(uses)
            self.code.extend(asm(opcode))
            self.slots.extend(requested)
            return count
        return 0

    def pair(self, args, uses):
        counts = Counter(args)
        if tuple(self.slots[-2:]) == args and all(uses[value] > count for value, count in counts.items()):
            candidate = Layout((*self.slots, *args), uses.copy())
            candidate.code.extend(asm("OP_2DUP"))
        elif (len(self.slots) >= 4 and tuple(self.slots[-4:-2]) == args
              and all(uses[value] == count for value, count in counts.items())):
            candidate = Layout((*self.slots[:-4], *self.slots[-2:], *args), uses.copy())
            candidate.code.extend(asm("OP_2SWAP"))
        else:
            return None
        candidate.uses.subtract(args)
        return candidate

    def move(self, depth):
        if depth < 3:
            self.code.extend(asm(("", "OP_SWAP", "OP_ROT")[depth]))
        else:
            self.code.extend(number(depth) + asm("OP_ROLL"))
        self.slots.pop(-depth - 1)

    def copy(self, depth):
        if depth < 2:
            self.code.extend(asm(("OP_DUP", "OP_OVER")[depth]))
        else:
            self.code.extend(number(depth) + asm("OP_PICK"))

    def discard(self, depth):
        if depth < 2:
            self.code.extend(asm(("OP_DROP", "OP_NIP")[depth]))
            self.slots.pop(-depth - 1)
        else:
            self.move(depth)
            self.code.extend(asm("OP_DROP"))
