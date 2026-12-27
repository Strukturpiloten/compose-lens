# Repository guidance for coding agents

Applies throughout ComposeLens.

## Shared engineering workflow

BoxFerry and the five Lens projects follow the [shared Orca agent guide](docs/development/orca-agents.md).
Containers and Website follow their own workflows. The BoxFerry Architect (Astra at `xhigh`)
leads Development, Maintenance, and Integration. The four-worker limit spans all eight projects
and includes nested workers and reservations. Use quiet direct handoffs and one event-first
monitor, with Luna at `medium` for routine reads.

BoxFerry owns the guide, the [local Codex configuration](.codex/config.toml), and these six local
profiles. Keep all eight files identical to the approved BoxFerry copies. Each link pairs the TOML
`name` with its canonical filename.

- [`implementation_worker`](.codex/agents/implementation-worker.toml)
- [`integration_worker`](.codex/agents/integration-worker.toml)
- [`presentation_worker`](.codex/agents/presentation-worker.toml)
- [`reviewer`](.codex/agents/reviewer.toml)
- [`specification_researcher`](.codex/agents/specification-researcher.toml)
- [`verifier`](.codex/agents/verifier.toml)

## Read before changing the repository

Always read:

1. `README.md`
2. `docs/architecture.md`
3. `docs/decisions/README.md`

Then read relevant material:

| Work                                                | Read                                                             |
| --------------------------------------------------- | ---------------------------------------------------------------- |
| Loading, interpolation, merge, profiles, resolution | `docs/processing-model.md` and linked ADRs                       |
| Canonical output, generated documents, source edits | `docs/rendering.md` and linked ADRs                              |
| Native coverage or public API                       | `docs/coverage.md`, `docs/api-stability.md`                      |
| Tests, fixtures, provider evidence                  | `docs/testing.md`, `fixtures/README.md`, `conformance/README.md` |
| Dependencies or releases                            | `docs/dependency-policy.md`, `docs/releasing.md`                 |
| Development environment                             | `docs/development-environment.md`                                |

Read affected accepted ADRs. Architectural changes require an ADR, explicit amendment, or superseding
decision in the same change. Skip unrelated historical ADRs.

## Scope

ComposeLens owns native Compose syntax, models, project loading, merging, profile selection,
interpolation, validation profiles, rendering, source locations, and diagnostics. It does not own
cross-format conversion, runtime inspection, Quadlet, Kubernetes deployment policy, or BoxFerry's
neutral application model. ComposeLens must not depend on BoxFerry.

## Origin policy

ComposeLens is implemented from scratch. Do not copy or mechanically translate source from
`compose_spec_rs`, Docker Compose, Podman Compose, Podlet, or another parser. Specifications,
public documentation, and versioned observable behavior may inform an independent implementation.

Differential evidence must record the implementation, version, command, inputs, environment, and
expected result. Third-party parsing dependencies require deliberate review and an ADR when they
constrain round-trip behavior or the public model.

## Non-negotiable behavior

- Parsing never reads process environment variables unless a caller explicitly supplies a provider.
- Unknown fields and `x-*` extensions are not silently discarded.
- Preserve scalar spelling and field-specific short or long forms when normalization could lose
  meaning.
- Preserve enough source and provenance for actionable diagnostics and safe conversion decisions.
- Keep provider/runtime compatibility claims versioned and evidence-backed.
- Treat user input as fallible; malformed input must not panic the process.
- Do not invoke providers, runtimes, networks, or generated commands from the library.
- Redact sensitive values from diagnostics, snapshots, logs, and `Debug` output by default.
- Start repository-owned complete YAML documents with `---`; marker-free YAML is allowed only as
  explicit parser test data.
- Pin every GitHub Action to a full commit SHA and append its exact release tag comment.
- Keep release validation unprivileged and reusable: validation-only dispatches must be unable to
  reach publication, and native provider evidence must bind the exact candidate, run, and task.
- Keep release notes concise and link to canonical technical documentation instead of duplicating
  field and test inventories.

## Canonical development commands

ComposeLens requires Rust 1.98.1+ with Rust 2024; `rust-toolchain.toml` pins the normal toolchain.

```console
./scripts/check-all.sh
./scripts/check-files.sh --check
cargo fmt --all -- --check
cargo ci-check
cargo ci-policy
cargo ci-clippy
cargo ci-test
cargo ci-doctest
RUSTDOCFLAGS="-D warnings" cargo ci-doc
cargo +1.98.1 ci-check
cargo +1.98.1 ci-policy
cargo deny check
cargo test --locked --test conformance
cargo test --locked --test runtime_conformance
cargo test --locked --test real_world
cargo test --locked --test public_api
cargo package --locked
```

`ci-*` aliases use locked resolution and applicable workspace features/targets. Do not weaken
checks or lints. Provider capture is explicit, ignored by ordinary tests, and documented in
`conformance/README.md`.

## GitHub issue-to-PR workflow

Integration follows the shared issue-to-PR sequence. Inspect status and the full diff, preserve
unrelated work, and check for duplicate issues and pull requests. Open one focused issue when
needed and use `TheRealBecks/issue<NUMBER>` for issue branches from the assigned base.

Run applicable formatting, lint, and whitespace checks on changed files after the final edit,
before committing and before opening or updating an ordinary pull request. Use the
[changed-file checks](docs/testing.md#local-validation-before-a-pull-request).
Local tests and full local CI are optional for ordinary pull requests. Follow explicitly assigned
validation and release qualification requirements.

Stage explicit in-scope paths, run `git diff --cached --check`, and verify that the staged content
matches the reviewed diff and validation evidence. Make one intentional commit, push, and open a
ready pull request with `Closes #<NUMBER>` when working from an issue.
Read back and report the issue, branch, commit, validation, URL, and checks.

Use `feat`, `fix`, `perf`, `refactor`, or `revert` only for release-worthy code changes. Use
`docs`, `test`, `ci`, `build`, `style`, or `chore` for documentation and maintenance so
release-plz ignores them.
Review every new narrow hosted CI path against the trusted-base classifier and
executable-documentation coverage before expanding the policy.

## Workspace scope and standing GitHub authorization

The maintainer grants standing authorization for assigned work only in these repositories:

- `Strukturpiloten/boxferry`
- `Strukturpiloten/compose-lens`
- `Strukturpiloten/podman-lens`
- `Strukturpiloten/quadlet-lens`
- `Strukturpiloten/boxferry-website`
- `Strukturpiloten/docker-lens`
- `Strukturpiloten/kubernetes-lens`
- `Strukturpiloten/containers`

The explicit allowlist governs issues, pull requests, branches, settings, and workflows. An
upstream link or discovered checkout confers no authority. Keep to the assigned scope and later
user limits. Unrelated backlog and discussion-only proposals remain outside the assignment.

Assigned work covers [routine operations and eligible protected merges](docs/development-environment.md#standing-authorization)
without renewed owner approval. Escalate reserved actions and unresolved blockers through the Architect.

Explicit owner approval is required for deliberate product or image releases, deliberately opening
or merging release or deployment PRs, manual production deploys, changed deployment behavior,
bypasses, changes to protections, administration, privileges or security, major out-of-scope
decisions, irreversible loss, and owner-only access. Follow existing reviews, CI, environment
approvals, and protections.

The Architect records one scoped Integration writer for Git, GitHub, and worktree writes. Prefer
the checked-in `integration_worker`. If it is missing or unusable, the Architect may assign one
verified `gpt-6.2-sol` worker with `high` reasoning and existing rights. Record the reason and
exact handoff of repository, checkout, allowed writes, head, base, evidence, and pending work.
Confirm any outgoing writer has stopped before activating the substitute.

The Architect reviews the diff and evidence before directing a merge. Immediately before merging,
Integration verifies that the reviewed head is current and the PR is ready, mergeable, independently
reviewed, and satisfies required checks, approvals, and branch and environment protections. Use
the normal protected merge process with an exact-head safeguard and honor branch protection without
administrator overrides. Read back the merged state and merge commit, synchronize local `main`
with `origin/main`, and verify [cleanup](docs/development-environment.md#worktree-cleanup).

## Agent roles and verification

- Writers need separate checkouts and an agreed public contract. Research and review are read-only.
- The reviewer checks the original requirements and independent expected results.
- After writing finishes, the verifier runs assigned checks without tracked-file edits. For an
  ordinary pull request, check applicable formatting, lint, and whitespace on changed files.
  Run local tests or full local CI only when assigned. Ignored build artifacts and caches are
  allowed. Run at most one complete gate or heavy runtime suite at a time across this workspace.
  The Architect reviews validation evidence and directs the assigned Integration writer.

`./scripts/check-all.sh` formats by default. When full local CI is assigned to a verifier, use
`./scripts/check-all.sh --check` to run the same checks without formatting. A later edit
invalidates full-run evidence for the edited candidate.

## Cross-repository workflow and version policy

- Align equivalent local/PR/main/release definitions across BoxFerry, ComposeLens, PodmanLens,
  QuadletLens, DockerLens, and the website. Identify canonical definitions and all consumers;
  coordinate updates, validate each consumer, and link justified differences/follow-ups.
- Reuse shared scripts/actions/workflows; preserve native conformance and thresholds. BoxFerry
  owns application suites; Lens products must not depend on it.
- Added/changed software needs explicit versions and supported integrity records: image
  version tags plus digests; Action/workflow full SHAs plus exact release-tag comments;
  downloaded-tool versions plus verified checksums; package declarations plus lockfile integrity.
  Document unavailable-integrity exceptions; never invent checksums or weaken reviewed pins.
- Added/changed/moved/removed pins or definitions require same-change Renovate ownership,
  paths/extraction, grouping, approvals, and regression review. Update configuration/consumers
  together or document verified no-change evidence. Avoid duplicate managers; preserve historical
  evidence and intentional fixtures. Follow `docs/dependency-policy.md`.
- Preserve least privilege, exact-candidate evidence, failure propagation, budgets, privacy, and
  cleanup. Follow `docs/releasing.md`; never claim planned automation is delivered. One passing
  repository does not prove rollout completion. These rules grant no additional authority.

## Code discovery

For code discovery, use codebase-memory first, then an existing usable CodeGraph index. Do not create
an index without user authorization. Fall back to `rg` and targeted reads when graphs are unavailable
or insufficient. Start with `rg` for literals, configuration, scripts, and documentation.
