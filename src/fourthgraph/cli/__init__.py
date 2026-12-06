"""Command dispatch shared by installed and standalone 4thGraph executables."""

import sys


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else None
    if command in ("build", "inspect"):
        from fourthgraph.cli.build import command as run_build
        return run_build(command, args[1:])
    if command == "compare":
        from fourthgraph.cli.compare import main as run_compare
        return run_compare(args[1:])
    if command == "validate-spend":
        from fourthgraph.cli.spend import main as run_spend
        return run_spend(args[1:])
    if command == "experiment":
        from fourthgraph.benchmark.experiment import main as run_experiment
        return run_experiment(args[1:])
    if command == "contract":
        from fourthgraph.workflow.contract_plan import main as run_contract
        return run_contract(args[1:])
    if command == "project-contract":
        from fourthgraph.cli.project_contract import main as run_project_contract
        return run_project_contract(args[1:])
    if command == "cpn":
        from fourthgraph.workflow.cpn_cli import main as run_cpn
        return run_cpn(args[1:])
    if command == "script-build":
        from fourthgraph.compiler.script.builder import main as run_builder
        return run_builder(args[1:])
    if command == "curve-multiply":
        from fourthgraph.workflow.curve_cli import main as run_curve
        return run_curve(args[1:])
    if command == "preimage-constructor":
        from fourthgraph.workflow.preimage_constructor import main as run_constructor
        return run_constructor(args[1:])
    if command == "pels-witness":
        from fourthgraph.workflow.pels import witness_main
        return witness_main(args[1:])
    from fourthgraph.workflow.protocol import legacy_main
    return legacy_main(args)
