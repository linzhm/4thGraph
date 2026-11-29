"""Build a bounded CPN Script constructor as a self-contained WASM module.

The compiler supplies an already compiled locking Script and inclusive input
bounds. This module constructs only canonical Script-number pushes; it does
not execute the locking Script, construct a transaction, or authorize it.
"""

MAX_INPUTS = 64
PORTABLE_MIN = -2_147_483_647
PORTABLE_MAX = 2_147_483_647
MAX_LOCK_BYTES = 1_048_576
MAX_PROFILE_BYTES = 65_536


def _align(value):
    return (value + 15) & ~15


def _wat_bytes(value):
    return ''.join(f'\\{byte:02x}' for byte in value)


def kernel_wat(profile: bytes, lock_script: bytes, bounds) -> str:
    """Render WASM with fixed memory layout and caller-selected input ranges.

    Input is ``input_count`` little-endian signed i64 cells at ``input_ptr``.
    ``build_unlock()`` first clears the output and checks every cell, then
    emits minimal Script-number pushes. It returns 0 on success and -1 for
    an out-of-range input. The output is at ``unlock_ptr`` with current
    length ``unlock_len``. All ranges are inclusive. Lock, profile, input,
    and output areas are disjoint, but exported linear memory is mutable by
    the host; callers must independently trust and check the generated lock.
    """
    if type(profile) is not bytes or len(profile) > MAX_PROFILE_BYTES:
        raise ValueError('profile must be bounded bytes')
    if type(lock_script) is not bytes or not 0 < len(lock_script) <= MAX_LOCK_BYTES:
        raise ValueError('locking Script must be bounded nonempty bytes')
    if not isinstance(bounds, (tuple, list)) or not 1 <= len(bounds) <= MAX_INPUTS:
        raise ValueError('expected 1..64 bounded Script inputs')
    limits = []
    for pair in bounds:
        if (not isinstance(pair, (tuple, list)) or len(pair) != 2 or
                any(type(value) is not int for value in pair)):
            raise ValueError('each input requires integer inclusive bounds')
        low, high = pair
        if low < PORTABLE_MIN or high > PORTABLE_MAX or low > high:
            raise ValueError('input bounds exceed portable ScriptNum range')
        limits.append((low, high))

    count = len(limits)
    input_ptr = 0
    output_ptr = _align(count * 8)
    output_capacity = count * 5  # one push opcode + at most four data bytes
    lock_ptr = _align(output_ptr + output_capacity)
    profile_ptr = _align(lock_ptr + len(lock_script))
    pages = max(1, (profile_ptr + len(profile) + 65535) // 65536)
    checks = '\n'.join(
        f'''    (if (i32.or (i64.lt_s (i64.load (i32.const {8*i})) (i64.const {low}))
                     (i64.gt_s (i64.load (i32.const {8*i})) (i64.const {high})))
      (then (return (i32.const -1))))'''
        for i, (low, high) in enumerate(limits)
    )
    return f'''(module
  (memory (export "memory") {pages})
  (global $unlock_len (mut i32) (i32.const 0))
  (data (i32.const {lock_ptr}) "{_wat_bytes(lock_script)}")
  (data (i32.const {profile_ptr}) "{_wat_bytes(profile)}")
  (func (export "input_ptr") (result i32) (i32.const {input_ptr}))
  (func (export "input_count") (result i32) (i32.const {count}))
  (func (export "lock_ptr") (result i32) (i32.const {lock_ptr}))
  (func (export "lock_len") (result i32) (i32.const {len(lock_script)}))
  (func (export "profile_ptr") (result i32) (i32.const {profile_ptr}))
  (func (export "profile_len") (result i32) (i32.const {len(profile)}))
  (func (export "unlock_ptr") (result i32) (i32.const {output_ptr}))
  (func (export "unlock_len") (result i32) (global.get $unlock_len))

  ;; Encode only a number which has already passed its signed bounds check.
  (func $push_num (param $n i64) (param $at i32) (result i32)
    (local $mag i64) (local $size i32) (local $last i32) (local $neg i32)
    (if (i64.eqz (local.get $n))
      (then (i32.store8 (local.get $at) (i32.const 0))
            (return (i32.add (local.get $at) (i32.const 1)))))
    (if (i64.eq (local.get $n) (i64.const -1))
      (then (i32.store8 (local.get $at) (i32.const 79))
            (return (i32.add (local.get $at) (i32.const 1)))))
    (if (i32.and (i64.ge_s (local.get $n) (i64.const 1))
                 (i64.le_s (local.get $n) (i64.const 16)))
      (then (i32.store8 (local.get $at)
                        (i32.add (i32.const 80) (i32.wrap_i64 (local.get $n))))
            (return (i32.add (local.get $at) (i32.const 1)))))
    (local.set $neg (i64.lt_s (local.get $n) (i64.const 0)))
    (local.set $mag (local.get $n))
    (if (local.get $neg)
      (then (local.set $mag (i64.sub (i64.const 0) (local.get $n)))))
    (block $done
      (loop $digit
        (br_if $done (i64.eqz (local.get $mag)))
        (i32.store8 (i32.add (i32.add (local.get $at) (i32.const 1)) (local.get $size))
                    (i32.wrap_i64 (local.get $mag)))
        (local.set $size (i32.add (local.get $size) (i32.const 1)))
        (local.set $mag (i64.shr_u (local.get $mag) (i64.const 8)))
        (br $digit)))
    (local.set $last (i32.load8_u (i32.add (local.get $at) (local.get $size))))
    (if (i32.and (local.get $last) (i32.const 128))
      (then
        (i32.store8 (i32.add (i32.add (local.get $at) (i32.const 1)) (local.get $size))
                    (select (i32.const 128) (i32.const 0) (local.get $neg)))
        (local.set $size (i32.add (local.get $size) (i32.const 1))))
      (else
        (if (local.get $neg)
          (then (i32.store8 (i32.add (local.get $at) (local.get $size))
                            (i32.or (local.get $last) (i32.const 128)))))))
    (i32.store8 (local.get $at) (local.get $size))
    (i32.add (i32.add (local.get $at) (i32.const 1)) (local.get $size)))

  (func (export "build_unlock") (result i32)
    (local $i i32) (local $at i32)
    (global.set $unlock_len (i32.const 0))
    ;; Clear the entire fixed output so failed requests expose no stale data.
    (block $clear_done
      (loop $clear
        (br_if $clear_done (i32.ge_u (local.get $i) (i32.const {output_capacity})))
        (i32.store8 (i32.add (i32.const {output_ptr}) (local.get $i)) (i32.const 0))
        (local.set $i (i32.add (local.get $i) (i32.const 1)))
        (br $clear)))
{checks}
    (local.set $i (i32.const 0))
    (local.set $at (i32.const {output_ptr}))
    (block $encode_done
      (loop $encode
        (br_if $encode_done (i32.ge_u (local.get $i) (i32.const {count})))
        (local.set $at
          (call $push_num (i64.load (i32.shl (local.get $i) (i32.const 3))) (local.get $at)))
        (local.set $i (i32.add (local.get $i) (i32.const 1)))
        (br $encode)))
    (global.set $unlock_len (i32.sub (local.get $at) (i32.const {output_ptr})))
    (i32.const 0)))'''
