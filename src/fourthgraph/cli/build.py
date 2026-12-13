"""JSON transport for source builds and fixed optimizer plans."""

from pathlib import Path

from fourthgraph.cli.io import JsonParser, print_json, read_document
from fourthgraph.compiler.api import BUILD_SCHEMA, INSPECT_SCHEMA, KINDS, BuildRequest, build, decode_bindings, inspect
from fourthgraph.compiler.source import CompileError


_BUILD_OPTION_ARGS = ("optimize", "passes", "rules", "trace", "assume_input_ranges", "strip_wasm_names")


def _cli_request(args):
    options = {key: getattr(args, key) for key in _BUILD_OPTION_ARGS if getattr(args, key, None) is not None}
    if args.request is not None:
        if getattr(args, "link_groth16", None) is not None:
            raise ValueError("--link-groth16 requires explicit source arguments")
        if getattr(args, "link_verifier_package", None) is not None:
            raise ValueError("--link-verifier-package requires explicit source arguments")
        if args.source is not None or args.bind_bytes or args.kind or args.entry or options:
            raise ValueError("file requests and plans take their source, kind, entry and options from the document")
        raw, directory = read_document(args.request)
        return BuildRequest.read(raw, directory=directory)
    if args.source is None:
        raise ValueError("pass a Forth source or a build request")
    bindings = []
    for binding in args.bind_bytes:
        name, separator, hexadecimal = binding.partition("=")
        if not separator:
            raise ValueError("--bind-bytes requires NAME=HEX")
        bindings.append((name, hexadecimal))
    kind = args.kind or "word"
    if kind == "script-builder" and "optimize" in options:
        if options["optimize"] not in ("auto", "baseline"):
            raise ValueError("script-builder --optimize is auto or baseline")
        options["optimize"] = options["optimize"] == "auto"
    return BuildRequest(args.source, entry=args.entry, kind=kind, bindings=decode_bindings(bindings), options=options)


def command(mode, argv):
    parser = JsonParser(prog=f"4thgraph {mode}", description=__doc__)
    parser.add_argument("source", nargs="?", type=Path)
    document = parser.add_mutually_exclusive_group()
    document.add_argument("--request", metavar="FILE|-")
    if mode == "build":
        document.add_argument("--plan", metavar="FILE|-")
        parser.add_argument("--entry")
        parser.add_argument("--output", type=Path, help="directory for the WASM module and its ABI")
        link = parser.add_mutually_exclusive_group()
        link.add_argument("--link-groth16", type=Path, help="link a pinned BLS12-381 verifier configuration")
        link.add_argument("--link-verifier-package", type=Path, help="link an approved fixed-lock verifier package")
        parser.add_argument("--package-output", type=Path, help="copy the matched project contract package to a new directory")
        parser.add_argument("--optimize")
        parser.add_argument("--assume-input-ranges", action="store_true", default=None)
        parser.add_argument("--pass", dest="passes", action="append")
        parser.add_argument("--rule", dest="rules", action="append")
        parser.add_argument("--trace", action="store_true", default=None)
        parser.add_argument("--strip-wasm-names", action="store_true", default=None,
                            help="omit the WebAssembly debug name section")
    else:
        parser.set_defaults(entry=None)
    parser.add_argument("--kind", choices=KINDS)
    parser.add_argument("--bind-bytes", action="append", default=[])
    schema = BUILD_SCHEMA if mode == "build" else INSPECT_SCHEMA
    try:
        args = parser.parse_args(argv)
        if mode == "build" and args.package_output is not None and args.link_verifier_package is None:
            raise ValueError("--package-output requires --link-verifier-package")
        if getattr(args, "plan", None) is not None:
            from fourthgraph.benchmark.experiment import build_pinned_plan

            if (args.source is not None or args.bind_bytes or args.kind or args.entry
                    or args.link_groth16 or args.link_verifier_package or args.package_output
                    or args.output or any(getattr(args, key) is not None for key in _BUILD_OPTION_ARGS)):
                raise ValueError("--plan takes all build options from the document")
            document, _ = read_document(args.plan)
            result = build_pinned_plan(document)
        else:
            request = _cli_request(args)
            if mode == "build" and args.link_verifier_package is not None:
                if args.request is not None:
                    raise ValueError("--link-verifier-package requires explicit source arguments")
                from fourthgraph.compiler.verifier_package_link import VerifierPackageLink
                try:
                    linker = VerifierPackageLink(args.link_verifier_package)
                except (KeyError, TypeError) as error:
                    raise ValueError(f"invalid verifier package configuration: {error}") from error
                result = build(request, linked_verifier=linker, output=args.output)
                if args.package_output is not None:
                    linker.write_bundle(args.package_output)
            elif mode == "build" and args.link_groth16 is not None:
                from fourthgraph.compiler.verifier_link import groth16_link
                try:
                    linker = groth16_link(args.link_groth16)
                except (KeyError, TypeError) as error:
                    raise ValueError(f"invalid Groth16 link configuration: {error}") from error
                result = build(request, linked_verifier=linker, output=args.output)
            elif mode == "build":
                result = build(request, output=args.output)
            else:
                result = inspect(request)
    except (CompileError, ValueError, OSError) as error:
        code = getattr(error, "code", "compile_error" if isinstance(error, CompileError) else
                       "io_error" if isinstance(error, OSError) else "invalid_request")
        diagnostic = {"code": code, "message": str(error)}
        if getattr(error, "source", None) is not None:
            diagnostic["source"] = error.source
        if getattr(error, "parameter", None) is not None:
            diagnostic["parameter"] = error.parameter
        print_json({"schema": schema, "status": "failed", "diagnostic": diagnostic})
        return 2
    print_json(result)
    return 0
