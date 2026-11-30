# Working on 4thGraph

## Issue, branch, and PR checklist

- Before editing, read the [contribution and PR guide](CONTRIBUTING.md) and find or create one primary issue titled `Direction / component: observable outcome`. DSL, CPN, and ABI share the Compiler direction. Record the target, dependency and acceptance evidence; create a task branch/worktree only when work starts, e.g. `feat/cpn-198-layout-comparison`.
- Target `main` for independently accepted changes, `dev` for work requiring shared integration, and `spv-token/develop` for unaccepted SPV Token application work. Do not promote the whole integration branch by default.
- Use the PR template and keep unrelated changes out. Link partial work with `Refs #N`, real prerequisites with `Depends on #N`, and superseded work with `Replaces #N`. Use `Fixes #N` only at full acceptance on the intended final branch.
- Keep the PR Draft while required work or evidence is missing. Mark Ready when it can be reviewed; Ready is not merge approval. Return to Draft if the scope or base materially changes or required evidence becomes invalid.
- Close every task slot explicitly: merge the reviewed head into the intended base and verify the result, or close as superseded/abandoned with the reason. Verify any needed archive or downstream reference before retiring the remote source branch. Leave dirty worktrees and integration history intact.

## Implementation and verification

- Keep script projects self-contained under `projects/<name>/`. Put reusable compiler code and Forth libraries under `src/fourthgraph/`, SDK clients under `sdk/`, and developer launchers under `tools/`.
- Keep each project's compiler entry and Forth modules in standalone `.fth` files. Put project Forth modules under `forth/` when grouping them. Host code loads the files, supplies parameters and compiler primitives, and handles signing or replay.
- Start new projects with Copier using the [project scaffold](projects/template/README.md). Edit `manifest.yaml` and regenerate both READMEs when the project introduction or selected release changes.
- Update the affected documentation alongside changes to protocol behavior, public APIs, reproduction commands, or measured results. Use the [documentation templates and maintenance guide](docs/maintaining-docs.md) and run its checks for documentation changes.
- Use the local `workspace/` directories for dependencies, builds and logs. Keep selected artifacts, fixtures and evidence with their version under `projects/<name>/versions/` and link to them from the project and showcase pages.
- Preserve existing script bytes and vectors when moving directories. Update documentation links, SDK module paths and test working directories.
- Prefer a cloud Linux environment or Apple Container for full node validation. Do not start Docker.
- Use local Python/OpenSSL for focused development checks. Use GitHub Actions sparingly as a manual release check, not for the development iteration loop. Keep the project workflows manually triggered to avoid duplicate push/PR runs.
- Keep SM2/SM3/ZA semantics distinct from ECDSA. A local development evaluator is not evidence of consensus compatibility; use the independent BSV Node and chain-gang checks for complete inputs.
- Identify test-only keys/nonces. Keep production signing behind an external signer callback.
