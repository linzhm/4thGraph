"""WebAssembly binary section handling for source builds."""

_HEADER = b"\x00asm\x01\x00\x00\x00"


def _read_u32(wasm, cursor, end):
    value = 0
    for shift in range(0, 35, 7):
        if cursor >= end:
            raise ValueError("truncated WebAssembly unsigned LEB128")
        byte = wasm[cursor]
        cursor += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80 and value <= 0xFFFFFFFF:
            return value, cursor
    raise ValueError("invalid WebAssembly unsigned LEB128 u32")


def strip_name_section(wasm):
    """Remove only custom sections named `name`, preserving all other bytes."""
    if not wasm.startswith(_HEADER):
        raise ValueError("expected a WebAssembly version 1 header")

    parts = []
    keep = 0
    section = len(_HEADER)
    while section < len(wasm):
        size, payload = _read_u32(wasm, section + 1, len(wasm))
        end = payload + size
        if end > len(wasm):
            raise ValueError("truncated WebAssembly section payload")
        if wasm[section] == 0:
            size, name = _read_u32(wasm, payload, end)
            if name + size > end:
                raise ValueError("truncated WebAssembly custom section name")
            if size == 4 and wasm[name:name + size] == b"name":
                parts.append(wasm[keep:section])
                keep = end
        section = end

    if not parts:
        return wasm
    parts.append(wasm[keep:])
    return b"".join(parts)
