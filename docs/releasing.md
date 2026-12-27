# Release process

release-plz prepares version pull requests. The protected `Release` workflow is the only component
allowed to publish the crate, create a tag, or create a GitHub release.

## One-time GitHub configuration

- Install the organization-owned release GitHub App on `boxferry`, `compose-lens`, and
  `quadlet-lens` with repository Contents and Pull requests read/write permissions; disable webhooks.
- Store its client ID as organization variable `RELEASE_PLZ_APP_CLIENT_ID` and its private key as
  organization secret `RELEASE_PLZ_APP_PRIVATE_KEY`, limited to those repositories.
- Keep the default workflow token read-only. The App token is used only for preparation branches and
  pull requests so normal pull-request CI runs.
- Protect the `release` environment with a required reviewer and default-branch restriction.
- Keep crates.io trusted publishing bound to repository `compose-lens`, workflow `release.yml`, and
  environment `release`. Do not store a crates.io token in GitHub.
- Require the stable `Required CI` status in branch protection.

The preparation configuration disables publication, tags, and GitHub releases. Those actions remain
inside the protected workflow.

Release first invokes the ordinary complete CI workflow and the reusable provider-configuration
workflow for the exact candidate commit. `validation_only` runs those same prerequisites but cannot
reach the publication job. All 48 retained `observed` provider rows must complete; planned and
runtime-effect rows remain outside release validation and configuration evidence does not prove a
runtime deployment. The reusable CI selects all jobs for the exact release candidate even when
its diff would qualify for a narrow pull-request plan.

## Routine release

1. Merge a release-worthy code change into `main`.
2. Review the release-plz pull request, including Cargo version, lockfile, and `CHANGELOG.md`.
3. Obtain explicit owner approval through the Architect before merging the release PR through
   the normal protected process.
4. Obtain the required approval in the protected `release` environment.
5. Verify trusted publication, the attested crate and checksum, tag, and immutable GitHub release.

Only a merged pull request whose head starts with `release-plz-` dispatches publication. No local
release branch, manually created tag, or crates.io API token is needed.

## Release classification

GitHub uses the pull-request title as the squash commit title. release-plz prepares a release only
when an unreleased commit uses `feat`, `fix`, `perf`, `refactor`, or `revert`, with an optional scope
and breaking `!`. Intentional pre-1.0 API breaks use a breaking title and normally produce a minor
version.

Use `docs`, `test`, `ci`, `build`, `style`, or `chore` for non-release work. A shipped behavior change
with a maintenance title will not be published automatically; choose its title deliberately.

## Changelog

`CHANGELOG.md` is the release-note source. Each version needs a usable release section before
publication. Keep entries concise and link to canonical topic documentation rather than copying
models, fixtures, or test inventories.

Record user-visible changes in the single `Unreleased` section. Ordinary product pull requests
must not create a future numbered section, set its date, or bump the crate version. Release-plz
inserts only the dated version heading, with blank lines on both sides; the curated notes below
`Unreleased` thereby become that release's notes exactly once, without duplicate `Added`,
`Changed`, or `Fixed` headings.

Release-plz owns generated layout, and `.prettierignore` excludes only the changelog from Prettier.
Markdownlint and release-structure validation still apply.

The complete local gate and ordinary CI call `scripts/check-release-metadata.sh --development`.
This checks the current numbered section against the package version while allowing new notes under
`Unreleased`, including when a prepared release is newer than the latest published tag. CI for
`release-plz-*` pull requests selects `--release`; the Release workflow also uses `--release`,
including `validation_only` dispatches. Release validation requires empty `Unreleased` notes even
when tags are absent or already match the package version. Calling the script without an argument
retains this strict release behavior. Neither mode publishes anything or changes versions or notes.

These validation-context changes alter no dependency, tool, runner, action, or workflow revision.
Existing Renovate owners, extraction paths, groups, and approval rules remain unchanged.

## Recovery

Ordinary release preparation can be retried with `workflow_dispatch`. For owner-approved protected
publication recovery, rerun `Release` from the same default-branch commit after a transient failure.
It verifies an existing tag, replaces only its own draft release, and skips a crate already visible
on crates.io.

Never replace a published tag or release. If a workflow correction needs a new commit after an
unpublished tag was created, remove only that unpublished tag before retrying.

## Shared implementation and image qualification

Release preparation uses the manifest-selected immutable shared implementation. It preserves
release-plz 0.4.0 and the updated 0.5.148 Action wrapper. Caller-owned notes, package checks,
checksums, attestations and immutable GitHub-release hooks remain. Shared mechanics own protected
crates.io publication; validation-only execution cannot reach its credentialed publisher.

Release requests published API compatibility and the shared API job's distinct published receipt.
A generic candidate receipt is insufficient. Ordinary adoption does not publish software or
change protected release approval. Image qualification and updater activation are separate
GitHub CI work under issue #563; no local private-store/root-control requirement is added.
