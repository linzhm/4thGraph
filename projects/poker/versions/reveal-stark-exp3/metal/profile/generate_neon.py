"""Instantiate RISC Zero's pinned scalar evaluators on four adjacent ARM lanes."""

import argparse
from pathlib import Path
import re

LOAD = re.compile(
    r"(args\[\d+\]|arg\d+)\[(\d+ \* steps \+ \(\(cycle - kInvRate \* \d+\) & mask\))\]"
)
SCALAR_TRACE_ACCESS = re.compile(r"\[[^\]\n]*(?:cycle|steps)[^\]\n]*\]")
NAMESPACE = "risc0::circuit::rv32im_v2_neon"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rv32im_sys", type=Path)
    parser.add_argument("risc0_sys", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    extension = (args.risc0_sys / "cxx/fpext.h").read_text()
    extension = extension.replace('#include "fp.h"', '#include "neon_fp.h"')
    extension = extension.replace("namespace risc0", f"namespace {NAMESPACE}")
    extension = extension.replace("constexpr inline", "inline").replace("constexpr ", "")
    # The generated constraints use ring operations only. Division
    # by the vanishing polynomial is handled by the outer scalar-derived factors.
    extension, separator, _ = extension.partition("/// Raise an FpExt to a power")
    if not separator:
        raise ValueError("unsupported upstream extension-field header")
    extension += f"#undef BETA\n#undef NBETA\n\n}} // namespace {NAMESPACE}\n"
    (args.out / "neon_fpext.h").write_text(extension)

    for file in sorted((args.rv32im_sys / "kernels/cxx").glob("rust_poly_fp_*.cpp")):
        text = re.sub(r"^  //.*\n", "", file.read_text(), flags=re.MULTILINE)
        text = text.replace('#include "fp.h"\n#include "fpext.h"', '#include "neon_fpext.h"')
        text = text.replace("risc0::circuit::rv32im_v2", NAMESPACE)
        # A lookback of four scalar rows is exactly one packed row.
        text = text.replace("constexpr size_t kInvRate = 4;", "constexpr size_t kInvRate = 1;")
        text = text.replace("constexpr FpExt ", "const FpExt ")
        text, count = LOAD.subn(r"load_trace(\1, \2)", text)
        if count == 0 or SCALAR_TRACE_ACCESS.search(text):
            raise ValueError(f"unsupported trace addressing in {file.name}")
        (args.out / file.name).write_text(text)


if __name__ == "__main__":
    main()
