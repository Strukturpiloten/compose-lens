# YAML backend 0.3.6 qualification

## Candidate and scope

On 2026-12-07, issue [246](https://github.com/Strukturpiloten/compose-lens/issues/246) was evaluated
from main `474839de418619aa15679e83d33cee3a7979acc9`. Dependency PR
[148](https://github.com/Strukturpiloten/compose-lens/pull/148), observed at head
`383ebd22802f59916c6b4bc8cddcfa5753dcbd62`, proposed these direct versions:

| Package    | Main             | PR 148  | Isolated candidate |
| ---------- | ---------------- | ------- | ------------------ |
| yaml-edit  | 0.3.2            | 0.3.6   | 0.3.6              |
| serde_json | 1.0.151          | 1.0.154 | 1.0.151            |
| sha2       | 0.10.9           | 0.11.3  | 0.10.9             |
| toml       | 1.1.4+spec-1.1.0 | 1.2.3   | 1.1.4+spec-1.1.0   |

Only the exact yaml-edit manifest declaration and its lockfile version/checksum change.
`cargo update -p yaml-edit --precise 0.3.6` retained every other locked package. The registry
checksum is `5df55a38673279c691015377f55503186026bc41d448892b01886cb7475cd121`.
Default features remain disabled. No upstream implementation source was copied or translated.

## Boundary result

With Rust 1.98.1 on local Linux, the unchanged test
`syntax::tests::block_boundary_guard_rejects_backend_scalars_crossing_siblings` passes with 0.3.2
and fails with isolated 0.3.6 at `!block_scalar_is_complete(...)`. Its authored input, shown here
with an explicit document marker, is:

```yaml
---
services:
  app:
    command: |2
      body
  sibling:
    image: later
```

The test used the raw backend, bypassing ComposeLens's private compatibility adapter. The newer
backend respects this boundary, so rejection is no longer the correct expectation. This repeats
the test-portability problem recorded in former issue
[128](https://github.com/Strukturpiloten/compose-lens/issues/128), which concerned 0.2.3 to 0.3.2
and raw comma omission. No 0.2.3 run is claimed here.

The replacement test constructs a real backend tree from same-length text with the sibling
indented into an implicit block. It asserts that a scalar actually starts at the authored block
offset and crosses its end, then checks rejection against the original boundary. It also checks
acceptance of the compatible complete tree and rejection when the scalar or its body is missing. Both 0.3.2
and 0.3.6 pass these expectations. Production syntax guards and diagnostic codes are unchanged.

## Focused evidence and remaining gate

The initial focused qualification passed these commands on both versions unless specified:

```console
cargo test --locked --lib syntax::tests
cargo test --locked --test syntax --test public_api --test real_world
```

These covered 8 unit, 17 syntax, 74 public API and 5 real-world tests, including malformed input,
both sibling services, original source spans, block decoding, interpolation and redaction.
On 0.3.6, the application, canonical rendering and generation suites also passed:

```console
cargo test --locked --test application_conformance --test rendering --test generated_rendering
```

That adds 11, 16 and 60 tests respectively. These are offline native assertions; no provider or
runtime compatibility result is implied. Complete local validation, coverage, MSRV and hosted
platform checks remain required before adopting the candidate.

## Proposal separation

The consumer override matches Cargo, the crate datasource and the exact `yaml-edit` name. Its
group name and slug separate the backend from ordinary Rust dependencies for all update types.
The common/Rust presets at `79833af33f6bd48c8989ab36c3353b26c7005995` remain canonical.

`scripts/test-automation-contract.py` checks the override's exact allowed fields. Its explicit
`--native-renovate-contract <verified-cache>` mode was run with the selected digest-pinned
Renovate 44.139.0 cache. Real Cargo extraction and rule application checked 24 package/update-type
combinations, plus wrong-manager, wrong-datasource and similar-name controls. `serde_json`, `sha2`
and `toml` retain their inherited groups; all four retain the three-day age and existing approval,
automerge, enablement and integrity-related settings. No registry lookup or bot write was performed.
After this policy reaches main, Renovate must reconcile PR 148 and propose remaining ordinary
updates separately; this local proof does not claim that live reconciliation has occurred.

## Extension failures found by complete validation

After rebasing onto `f6b02ce406fb669e7400b817bb55e3529a0e2374` (serde_json 1.0.157), the independent
complete gate found two extension assertions. One complete locked workspace run with
`cargo test --locked --workspace --all-targets --all-features --no-fail-fast` confirmed that only
these two tests failed; the earlier focused suites did not cover them.

For `x-data` containing `ordinary: first`, `&label plainkey: anchored-key`, and `next: last`, 0.3.2
has two mapping entries and decodes the first value as `first &label plainkey: anchored-key`.
Its raw tree has no parse error, but the native structural guard reports
`compose.yaml.unparsed-input` at the anchor. Version 0.3.6 has three distinct entries, preserves
the property-bearing key's raw `&label plainkey` spelling/span with false strict-string status,
and resolves an adjacent `*label` to `plainkey`, not `anchored-key`. It has no syntax/merge
diagnostic. Preservation output is byte-identical and reparses to the same entry order, values,
key classification and alias value. The generated extension API still cannot create anchors or
non-string keys; canonical output is not a preservation path for unsupported key presentation.
A real same-length backend tree with a swallowed declaration now enters the private production
finalizer also used by `SyntaxDocument::parse`. The test asserts result invalidity, the emitted
diagnostic code and full anchor-to-EOF span, and original source/preservation output. A control
run in an isolated source copy passes; removing the production guard loop makes this regression
fail at its invalidity assertion. This verifies diagnostic application independently of either
backend's defect, rather than constructing the expected diagnostic in test code.

For the generated folded input `"\tfirst\nsecond"`, 0.3.2 returns
`InvalidFoldedExtensionString`: its compatible parse retains only `"\tfirst"` and reports syntax
and incomplete-block diagnostics. Version 0.3.6 accepts generated `>2-` with physical lines
`"  \tfirst"` and `"  second"`, decoding exactly `"\tfirst\nsecond"`. This backend improvement
cannot silently expand the construction boundary declared in ADR 0030. The constructor now
explicitly rejects a first nonempty content line beginning with a tab, retaining the same public
error and redaction for plain/protected inputs. CR/control rejection and exact parse-back remain.
The supported `"one\ttwo"`, `"one\n\tsecond"` and `"  \tfirst\nsecond"` cases round-trip exactly
on both backend versions and remain covered as positive cases. Authored YAML parsing is unchanged.

After the extension corrections, 0.3.6 passes 257 focused Rust tests and 34 Python consumer
contracts, including all 16 extension cases, 9 syntax unit guards, public API, generation, source
preservation and repository policy. The portable 9 unit guards and 15 extension cases also pass
on 0.3.2; its known anchored-key parsing defect excludes the new positive structural case.
Clippy, file/Python quality, dependency audit and native Renovate ownership/grouping validation
pass for the final candidate. The manager must still rerun the independent complete gate.
