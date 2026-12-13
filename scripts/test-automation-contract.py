#!/usr/bin/env python3
"""Consumer-owned source integration expectations; no engines or publication."""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml
from boxferry_ci import __file__ as shared_module_file
from boxferry_ci import cargo_tools, devcontainer_validation
from boxferry_ci import tooling as shared_tooling
from boxferry_ci.contracts import ContractError
from boxferry_ci.gate import GateFailure, verify_devcontainer_gate
from boxferry_ci.planner import Comparison, path_profiles
from boxferry_ci.policy import load_policy

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / ".github/automation.json").read_text())
POLICY = load_policy(ROOT / "scripts/validation-policy.json")


class ConsumerContractTests(unittest.TestCase):
    def test_yaml_backend_override_changes_only_its_group(self) -> None:
        config = json.loads((ROOT / ".github/renovate.json").read_text())
        rules = [
            rule
            for rule in config["packageRules"]
            if "yaml-edit" in rule.get("matchPackageNames", [])
        ]
        self.assertEqual(len(rules), 1)
        self.assertEqual(
            {key: value for key, value in rules[0].items() if key != "description"},
            {
                "matchManagers": ["cargo"],
                "matchDatasources": ["crate"],
                "matchPackageNames": ["yaml-edit"],
                "groupName": "YAML backend",
                "groupSlug": "yaml-backend",
            },
        )

    def test_lifecycle_image_selection_does_not_require_an_environment_selector(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tools = Path(temporary)
            # Isolate the selector boundary: stub the earlier venv prerequisite and
            # stop at the following missing-Cargo-home diagnostic before other tools.
            python = tools / "python3"
            python.write_text(
                '#!/bin/bash\n[[ "$1 $2" == "-m venv" ]] || exit 99\n'
                '/bin/mkdir -p "$3/bin"\n/bin/ln -s /bin/true "$3/bin/python"\n'
            )
            python.chmod(0o755)
            for selector in (None, "/opt/compose-lens-file-tools", "/tmp/unexpected-tools"):
                with self.subTest(selector=selector):
                    environment = {"PATH": str(tools) + os.pathsep + os.environ["PATH"]}
                    if selector is not None:
                        environment["COMPOSE_LENS_NODE_TOOLS_ROOT"] = selector
                    result = subprocess.run(
                        ["bash", str(ROOT / ".devcontainer/verify-tools.sh")],
                        env=environment,
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                    self.assertEqual(result.returncode, 1)
                    expected = (
                        "Unexpected ComposeLens image Node installation"
                        if selector == "/tmp/unexpected-tools"
                        else "ComposeLens Dev Container is missing CARGO_HOME."
                    )
                    self.assertIn(expected, result.stderr)

    def test_image_formatters_survive_both_finite_runtime_paths(self) -> None:
        config = json.loads((ROOT / ".devcontainer/devcontainer.json").read_text())
        provider_environment = dict(
            value.split("=", 1)
            for value in devcontainer_validation._runtime_environment(config, {}, "compose-lens")
        )
        image = (ROOT / ".devcontainer/Dockerfile").read_text()
        links = re.findall(
            r"ln -s (/opt/compose-lens-file-tools/node_modules/\.bin/\S+) "
            r"(/usr/local/bin/[^;\s]+);",
            image,
        )
        self.assertEqual(
            links,
            [
                (f"/opt/compose-lens-file-tools/node_modules/.bin/{name}", f"/usr/local/bin/{name}")
                for name in ("markdownlint-cli2", "prettier")
            ],
        )
        for label, path in (
            ("developer", config["containerEnv"]["PATH"]),
            ("provider", provider_environment["PATH"]),
        ):
            with self.subTest(runtime=label), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                # Relocate every finite PATH entry into a private image filesystem fixture.
                environment = {"PATH": ":".join(str(root / part[1:]) for part in path.split(":"))}
                for source, destination in links:
                    executable = root / source[1:]
                    executable.parent.mkdir(parents=True, exist_ok=True)
                    executable.write_text("#!/bin/bash\nprintf '%s\\n' selected-installation\n")
                    executable.chmod(0o755)
                    public = root / destination[1:]
                    public.parent.mkdir(parents=True, exist_ok=True)
                command = "command -v markdownlint-cli2 && command -v prettier"
                missing = subprocess.run(
                    ["/bin/bash", "-c", command], env=environment, capture_output=True, timeout=10
                )
                self.assertEqual(missing.returncode, 1)
                for source, destination in links:
                    (root / destination[1:]).symlink_to(root / source[1:])
                found = subprocess.run(
                    ["/bin/bash", "-c", command + "; markdownlint-cli2; prettier"],
                    env=environment,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(found.returncode, 0, found.stderr)
                self.assertEqual(
                    found.stdout.splitlines(),
                    [str(root / destination[1:]) for _, destination in links]
                    + ["selected-installation"] * 2,
                )

    def test_node_tool_dispatch_fixtures(self) -> None:
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts/test-node-tools.py")],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_immutable_shared_source_has_one_authority(self) -> None:
        revision = MANIFEST["revision"]
        self.assertRegex(revision, r"^[a-f0-9]{40}$")
        for path in (ROOT / ".github/workflows").glob("*.yml"):
            for match in re.finditer(
                r"Strukturpiloten/boxferry/[^\s@]+@([a-f0-9]{40})", path.read_text()
            ):
                self.assertEqual(match[1], revision, path.name)
        config = json.loads((ROOT / ".github/renovate.json").read_text())
        self.assertEqual(
            config["extends"],
            [
                f"github>Strukturpiloten/boxferry//renovate-presets/{name}#{revision}"
                for name in ("common", "rust")
            ],
        )
        self.assertEqual(
            set(config) & {"minimumReleaseAge", "automerge", "lockFileMaintenance"}, set()
        )

    def test_release_packaging_uses_the_pinned_helper_from_source(self) -> None:
        release = (ROOT / ".github/workflows/release.yml").read_text()
        protected = release.split("\n  release:\n", 1)[1]
        job = protected.split("\n    steps:\n", 1)[0]
        self.assertIn("inputs.validation_only != true &&", job)
        self.assertIn("environment: release", job)

        checkout = protected.split("- name: Check out immutable shared automation", 1)[1]
        checkout = checkout.split("- name: Install locked shared Python tooling", 1)[0]
        self.assertIn("repository: Strukturpiloten/boxferry", checkout)
        self.assertIn(f"ref: {MANIFEST['revision']}\n          path: _automation", checkout)
        self.assertIn("persist-credentials: false", checkout)

        packaging = protected.split("- name: Build release package and checksum", 1)[1]
        packaging = packaging.split("- name: Attest release package", 1)[0]
        self.assertIn("CRATE: ${{ steps.metadata.outputs.crate }}", packaging)
        self.assertIn("working-directory: source", packaging)
        self.assertIn(
            'uv run --locked --project "${GITHUB_WORKSPACE}/_automation/automation"',
            packaging,
        )
        self.assertIn('python -m boxferry_ci.package_crate "${CRATE}"', packaging)
        self.assertIn(
            "subject-path: ${{ github.workspace }}/source/${{ steps.metadata.outputs.crate }}",
            protected,
        )
        self.assertIn('upload_asset "${CRATE}" "application/gzip"', protected)
        self.assertIn('upload_asset "${CRATE}.sha256" "text/plain"', protected)

    def test_provider_candidate_requires_every_verified_matrix_job(self) -> None:
        workflow = yaml.load(
            (ROOT / ".github/workflows/provider-conformance.yml").read_text(),
            Loader=yaml.BaseLoader,
        )
        jobs = workflow["jobs"]
        matrix_job = jobs["observed-provider-config"]
        matrix = matrix_job["strategy"]["matrix"]
        targets = matrix["target"]
        self.assertEqual(set(matrix), {"runner", "target"})
        self.assertEqual(len(matrix["runner"]), 1)
        self.assertEqual(len(targets), len(set(targets)))
        self.assertGreater(len(targets), 0)
        self.assertEqual(
            matrix_job["outputs"],
            {target: f"${{{{ steps.receipt.outputs.{target} }}}}" for target in targets},
        )
        capture, evidence, row = matrix_job["steps"][-3:]
        self.assertEqual(capture["id"], "conformance")
        self.assertEqual(evidence["id"], "evidence")
        self.assertEqual(evidence["if"], "always()")
        self.assertEqual(row["id"], "receipt")
        self.assertEqual(
            row["if"],
            "success() && steps.conformance.outcome == 'success' && "
            "steps.evidence.outcome == 'success'",
        )
        self.assertEqual(
            row["env"],
            {
                "TARGET": "${{ matrix.target }}",
                "VERIFIED_SHA": "${{ steps.candidate.outputs.sha }}",
                "MATRIX_TOTAL": "${{ strategy.job-total }}",
            },
        )

        gate = jobs["provider-candidate"]
        self.assertEqual(gate["needs"], "observed-provider-config")
        self.assertEqual(gate["if"], "${{ !cancelled() }}")
        self.assertEqual(gate["permissions"], {})
        self.assertEqual(
            gate["outputs"], {"candidate_sha": "${{ steps.receipt.outputs.candidate_sha }}"}
        )
        self.assertEqual(
            workflow["on"]["workflow_call"]["outputs"]["candidate_sha"]["value"],
            "${{ jobs.provider-candidate.outputs.candidate_sha }}",
        )
        (step,) = gate["steps"]
        self.assertEqual(
            step["env"],
            {
                "CANDIDATE_SHA": "${{ inputs.candidate_sha || github.sha }}",
                "MATRIX_RESULT": "${{ needs.observed-provider-config.result }}",
                "MATRIX_RECEIPTS": "${{ toJSON(needs.observed-provider-config.outputs) }}",
            },
        )

        candidate = "a" * 40

        def execute(
            script: str, env: dict[str, str]
        ) -> tuple[subprocess.CompletedProcess[str], str]:
            with tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / "output"
                result = subprocess.run(
                    ["bash", "-c", script],
                    env={**os.environ, **env, "GITHUB_OUTPUT": str(output)},
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=10,
                )
                return result, output.read_text() if output.exists() else ""

        receipts = {}
        for target in targets:
            result, output = execute(
                row["run"],
                {"TARGET": target, "VERIFIED_SHA": candidate, "MATRIX_TOTAL": str(len(targets))},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            key, receipt = output.strip().split("=")
            self.assertEqual(key, target)
            receipts[key] = receipt

        missing = {key: value for key, value in receipts.items() if key != targets[0]}
        mismatched = {**receipts, targets[0]: f"{'b' * 40}:{len(targets)}"}
        for status, selected, report, accepted in (
            ("success", candidate, receipts, True),
            ("failure", candidate, receipts, False),
            ("cancelled", candidate, receipts, False),
            ("skipped", candidate, receipts, False),
            ("success", candidate, {}, False),
            ("success", candidate, missing, False),
            ("success", candidate, mismatched, False),
            ("success", "invalid", receipts, False),
        ):
            with self.subTest(status=status, candidate=selected, receipts=report):
                result, output = execute(
                    step["run"],
                    {
                        "CANDIDATE_SHA": selected,
                        "MATRIX_RESULT": status,
                        "MATRIX_RECEIPTS": json.dumps(report),
                    },
                )
                if accepted:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(output, f"candidate_sha={candidate}\n")
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(output, "")

    def assert_service_permissions(self, workflow: str) -> None:
        header, boundary, jobs = workflow.partition("\njobs:\n")
        self.assertEqual(boundary, "\njobs:\n")
        self.assertEqual(re.findall(r"(?m)^permissions:.*$", header), ["permissions: {}"])
        self.assertEqual(re.findall(r"(?m)^cache-mode:.*$", header), ["cache-mode: none"])
        self.assertNotRegex(jobs, r"(?m)^ +cache-mode:")
        self.assertTrue(jobs.startswith("  eligibility:\n"))
        blocks = re.findall(r"(?ms)^    permissions:\n(.*?)(?=^    [a-z][a-z-]*:|\Z)", jobs)
        self.assertEqual(len(blocks), 1)
        rows = [
            line
            for line in blocks[0].splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        scopes = re.findall(r"(?m)^      ([a-z-]+): ([a-z-]+)$", "\n".join(rows))
        self.assertEqual(len(scopes), len(rows))
        self.assertEqual(len(scopes), 5)
        self.assertEqual(
            dict(scopes),
            {
                "actions": "write",
                "checks": "read",
                "contents": "read",
                "pull-requests": "write",
                "statuses": "write",
            },
        )

    def test_dependency_service_scopes_are_job_local_and_match_the_callee(self) -> None:
        workflow = (ROOT / ".github/workflows/dependency-eligibility.yml").read_text()
        self.assert_service_permissions(workflow)
        self.assert_service_permissions(
            workflow.replace("      statuses: write\n", "      statuses: write\n\n", 1)
        )
        self.assertIn(
            "uses: Strukturpiloten/boxferry/.github/workflows/shared-dependency-eligibility.yml@"
            + MANIFEST["revision"],
            workflow,
        )
        ci = (ROOT / ".github/workflows/ci.yml").read_text()
        self.assertNotRegex(ci, r"(?m)^\s+(?:pull-requests|checks): write\s*$")

    def test_dependency_service_rejects_missing_or_excessive_permissions(self) -> None:
        workflow = (ROOT / ".github/workflows/dependency-eligibility.yml").read_text()
        for before, after in (
            ("      pull-requests: write\n", "      pull-requests: read\n"),
            ("      checks: read\n", ""),
            ("      checks: read\n", "      checks: read\n      packages: write\n"),
            ("      statuses: write\n", "      statuses: write\n\n      issues: write\n"),
            ("permissions: {}\n", "permissions: write-all\n"),
            ("cache-mode: none\n", ""),
            ("cache-mode: none\n", "cache-mode: write\n"),
            ("    name: Trusted dependency metadata\n", "    cache-mode: write\n"),
        ):
            with self.subTest(before=before, after=after):
                changed = workflow.replace(before, after, 1)
                self.assertNotEqual(changed, workflow)
                with self.assertRaises(AssertionError):
                    self.assert_service_permissions(changed)

    def test_native_and_coverage_commands_remain_consumer_owned(self) -> None:
        quality = POLICY.task("rust-quality").commands
        self.assertIn(("cargo", "ci-application"), quality)
        self.assertIn(("bash", "scripts/test-provider-python-bootstrap.sh"), quality)
        self.assertEqual(
            quality[0], ("bash", ".devcontainer/verify-tools.sh", "--check-python-venv")
        )
        self.assertEqual(
            POLICY.task("coverage").commands[-1][-6:],
            (
                "--fail-under-regions",
                "88",
                "--fail-under-functions",
                "87",
                "--fail-under-lines",
                "89",
            ),
        )
        self.assertEqual(
            POLICY.local_commands["full"], (("bash", "scripts/check-all.sh", "--check"),)
        )

    def assert_shared_rust_calls(self, ci: str) -> None:
        self.assertEqual(
            ci.count("uses: Strukturpiloten/boxferry/.github/workflows/shared-rust-ci.yml@"), 3
        )
        for job, selector, task, successor in (
            ("rust", "rust", "rust-quality", "coverage"),
            ("coverage", "coverage", "coverage", "msrv"),
            ("msrv", "msrv", "msrv", "dependencies"),
        ):
            block = ci.split(f"  {job}:\n", 1)[1].split(f"  {successor}:\n", 1)[0]
            self.assertIn(task, POLICY.tasks)
            self.assertIn(f"select_{selector} == 'true'", block)
            self.assertIn("shared-rust-ci.yml@" + MANIFEST["revision"], block)
            self.assertIn("    permissions:\n      contents: read\n", block)
            self.assertEqual(
                set(re.findall(r"(?m)^      ([a-z_]+):", block.split("    with:\n", 1)[1])),
                {
                    "candidate_sha",
                    "automation_sha",
                    "policy_sha",
                    "config_path",
                    "task",
                    "require_configured_task",
                },
            )
            for binding in (
                "candidate_sha: ${{ github.sha }}",
                "automation_sha: " + MANIFEST["revision"],
                "policy_sha: ${{ github.event.pull_request.base.sha || github.event.merge_group.base_sha || github.sha }}",
                "config_path: scripts/validation-policy.json",
                "task: " + task,
            ):
                self.assertIn(binding, block)
            self.assertEqual(
                re.findall(r"(?m)^      require_configured_task: (.+)$", block), ["true"]
            )

    def test_shared_coverage_job_binds_the_candidate_without_tool_overrides(self) -> None:
        ci = (ROOT / ".github/workflows/ci.yml").read_text()
        self.assert_shared_rust_calls(ci)
        self.assertEqual(
            POLICY.task("coverage").commands,
            (
                ("cargo", "llvm-cov", "clean", "--locked"),
                (
                    "cargo",
                    "llvm-cov",
                    "--locked",
                    "--no-clean",
                    "--workspace",
                    "--all-features",
                    "--all-targets",
                    "--summary-only",
                    "--fail-under-regions",
                    "88",
                    "--fail-under-functions",
                    "87",
                    "--fail-under-lines",
                    "89",
                ),
            ),
        )
        release = (ROOT / ".github/workflows/release.yml").read_text()
        self.assertIn("uses: ./.github/workflows/ci.yml", release)
        self.assertIn("api_purpose: published", release)

    def test_shared_rust_calls_reject_missing_or_false_strict_flags(self) -> None:
        ci = (ROOT / ".github/workflows/ci.yml").read_text()
        for job, successor in (
            ("rust", "coverage"),
            ("coverage", "msrv"),
            ("msrv", "dependencies"),
        ):
            start = ci.index(f"  {job}:\n")
            end = ci.index(f"  {successor}:\n", start)
            block = ci[start:end]
            flag = "      require_configured_task: true\n"
            self.assertEqual(block.count(flag), 1)
            for replacement in ("", "      require_configured_task: false\n"):
                changed = ci[:start] + block.replace(flag, replacement, 1) + ci[end:]
                with (
                    self.subTest(job=job, replacement=replacement),
                    self.assertRaises(AssertionError),
                ):
                    self.assert_shared_rust_calls(changed)

    def test_explicit_msrv_task_preserves_selected_fallback_and_budget(self) -> None:
        from dataclasses import replace

        expected = (("cargo", "ci-check"), ("cargo", "ci-policy"))
        previous = replace(
            POLICY, tasks={name: task for name, task in POLICY.tasks.items() if name != "msrv"}
        ).task("msrv")
        self.assertIn("msrv", POLICY.tasks)
        selected = POLICY.tasks["msrv"]
        self.assertEqual(previous.commands, expected)
        self.assertEqual(previous.timeout_seconds, 900)
        self.assertEqual(selected.commands, expected)
        self.assertEqual(selected.timeout_seconds, 900)
        self.assertEqual(selected, previous)

    def test_feature_qualification_has_only_the_required_read_permissions(self) -> None:
        workflow = (ROOT / ".github/workflows/devcontainer-feature-qualification.yml").read_text()
        header, jobs = workflow.split("\njobs:\n", 1)
        self.assertEqual(
            header.split("permissions:\n", 1)[1],
            "  contents: read\n  checks: read\n  statuses: read",
        )
        self.assertNotIn("permissions:", jobs)
        self.assertIn("shared-devcontainer-updates.yml@" + MANIFEST["revision"], jobs)
        self.assertIn("automation-sha: " + MANIFEST["revision"], jobs)

    def test_candidate_coverage_metadata_and_dispatch_fail_closed(self) -> None:
        # Execute the admitted verifier with synthetic executables; no builds,
        # installation or network. Their channel assertions exercise forwarding.
        selected = cargo_tools.select(ROOT, "cargo-llvm-cov", require_candidate=True)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / ".devcontainer").mkdir()
            metadata = root / ".devcontainer/Dockerfile"
            original = (ROOT / ".devcontainer/Dockerfile").read_text()
            metadata.write_text(original)
            (root / "rust-toolchain.toml").write_text((ROOT / "rust-toolchain.toml").read_text())
            binary = root / "bin"
            binary.mkdir()

            def executable(name: str, body: str) -> Path:
                path = binary / name
                path.write_text("#!/bin/sh\nset -eu\n" + body)
                path.chmod(0o755)
                return path

            channel_assertion = f'[ "$RUSTUP_TOOLCHAIN" = "{selected.rust_channel}" ]\n'
            executable("rustup", "exit 0\n")
            executable(
                "rustc", channel_assertion + f"printf 'rustc {selected.rust_channel} (test)\\n'\n"
            )
            executable(
                "cargo",
                channel_assertion
                + f'if [ "$1" = --version ]; then printf \'cargo {selected.rust_channel} (test)\\n\'; else exec cargo-llvm-cov "$@"; fi\n',
            )
            plugin = executable(
                "cargo-llvm-cov", f"printf 'cargo-llvm-cov {selected.version}\\n'\n"
            )
            environment = {"PATH": str(binary), "CARGO_HOME": str(root / "home")}
            self.assertEqual(cargo_tools.verify(selected, root, environment), plugin)
            plugin.write_text("#!/bin/sh\nprintf 'cargo-llvm-cov 99.98.97\\n'\n")
            with self.assertRaisesRegex(ContractError, "declared"):
                cargo_tools.verify(selected, root, environment)
            executable("cargo-llvm-cov", f"printf 'cargo-llvm-cov {selected.version}\\n'\n")
            shadow = root / "home/bin/cargo-llvm-cov"
            shadow.parent.mkdir(parents=True)
            shutil.copyfile(plugin, shadow)
            with self.assertRaisesRegex(ContractError, "shadows"):
                cargo_tools.verify(selected, root, environment)
            shadow.unlink()
            (root / ".cargo").mkdir()
            (root / ".cargo/config.toml").write_text('[alias]\nllvm-cov="!false"\n')
            with self.assertRaisesRegex(ContractError, "overrides"):
                cargo_tools.verify(selected, root, environment)
            (root / ".cargo/config.toml").unlink()
            executable("rustc", "printf 'rustc 99.98.97 (wrong)\\n'\n")
            with self.assertRaisesRegex(ContractError, "candidate Rust"):
                cargo_tools.verify(selected, root, environment)
            metadata.unlink()
            with self.assertRaisesRegex(ContractError, "candidate Dockerfile"):
                cargo_tools.select(root, "cargo-llvm-cov", require_candidate=True)
            metadata.write_text(
                original.replace(
                    f"ARG CARGO_LLVM_COV_VERSION={selected.version}",
                    "ARG CARGO_LLVM_COV_VERSION=latest",
                )
            )
            with self.assertRaises(ContractError):
                cargo_tools.select(root, "cargo-llvm-cov", require_candidate=True)
            metadata.write_text(original)
            (root / "rust-toolchain.toml").write_text('[toolchain]\nchannel="stable"\n')
            with self.assertRaisesRegex(ContractError, "exact"):
                cargo_tools.select(root, "cargo-llvm-cov", require_candidate=True)

    def test_coverage_has_one_version_owner_and_one_narrow_hold_exception(self) -> None:
        config = json.loads((ROOT / ".github/renovate.json").read_text())
        dockerfile = (ROOT / ".devcontainer/Dockerfile").read_text()
        owners = []
        for manager in config["customManagers"]:
            if manager["managerFilePatterns"] != ["/^\\.devcontainer/Dockerfile$/"]:
                continue
            for expression in manager["matchStrings"]:
                pattern = re.sub(r"\(\?<([A-Za-z_]\w*)>", r"(?P<\1>", expression)
                owners.extend(
                    manager["description"]
                    for match in re.finditer(pattern, dockerfile)
                    if match.groupdict().get("depName") == "cargo-llvm-cov"
                )
        self.assertEqual(owners, ["Update versioned Dev Container tools"])
        # The temporary hold follows the coverage exception and matches a different identity.
        *_, exception, automation_hold = config["packageRules"]
        self.assertEqual(automation_hold["matchDatasources"], ["github-digest"])
        self.assertEqual(automation_hold["matchPackageNames"], ["Strukturpiloten/boxferry"])
        self.assertEqual(
            {key: value for key, value in exception.items() if key != "description"},
            {
                "matchManagers": ["custom.regex"],
                "matchDatasources": ["crate"],
                "matchFileNames": [".devcontainer/Dockerfile"],
                "matchPackageNames": ["cargo-llvm-cov"],
                "enabled": True,
            },
        )
        for manager in config["customManagers"]:
            self.assertTrue(all("cargo install" not in value for value in manager["matchStrings"]))

    def test_image_caller_keeps_original_plan_and_exact_bound_gate(self) -> None:
        ci = (ROOT / ".github/workflows/ci.yml").read_text()
        self.assertEqual(
            POLICY.jobs,
            (
                "rust",
                "msrv",
                "dependencies",
                "api",
                "documentation",
                "coverage",
                "lockfile-release-age",
                "devcontainer-validation",
            ),
        )
        image = ci.split("  devcontainer-validation:\n", 1)[1].split("  pr-gate:\n", 1)[0]
        self.assertIn("    needs: validation-plan\n", image)
        self.assertIn(
            "    if: needs.validation-plan.outputs.select_devcontainer_validation != 'false'\n",
            image,
        )
        self.assertIn("    permissions:\n      contents: read\n", image)
        self.assertIn(
            "shared-devcontainer-validation.yml@"
            + MANIFEST["revision"]
            + " # automation-v1 interface v1",
            image,
        )
        self.assertEqual(
            set(re.findall(r"^      ([a-z_]+):", image.split("    with:\n", 1)[1], re.MULTILINE)),
            {"candidate_sha", "policy_sha", "automation_sha", "config_path"},
        )
        for binding in (
            "candidate_sha: ${{ github.sha }}",
            "policy_sha: ${{ github.event.pull_request.base.sha || github.event.merge_group.base_sha || github.sha }}",
            "automation_sha: " + MANIFEST["revision"],
            "config_path: scripts/validation-policy.json",
        ):
            self.assertIn(binding, image)
        self.assertIn(
            "select_devcontainer_validation: ${{ steps.plan.outputs.select_devcontainer_validation }}",
            ci,
        )
        aggregate = ci.split("  pr-gate:\n", 1)[1]
        for job in ("validation-plan", *POLICY.jobs):
            self.assertIn(f"      - {job}\n", aggregate)
        self.assertIn("    if: always()\n", aggregate)
        self.assertIn("boxferry_ci gate --devcontainer-validation", aggregate)
        self.assertIn('--plan-json "${PLAN_JSON}" --needs-json "${NEEDS_JSON}"', aggregate)
        self.assertIn("PLAN_JSON: ${{ needs.validation-plan.outputs.plan }}", aggregate)
        self.assertIn("NEEDS_JSON: ${{ toJSON(needs) }}", aggregate)
        self.assertNotIn("shared-devcontainer-updates.yml@", ci)

    def test_actual_trusted_seed_and_adopted_prose_use_exact_image_receipts(self) -> None:
        # Reconstruct the exact reviewed preseed bytes, independently admitted by the source.
        adopted_bytes = (ROOT / "scripts/validation-policy.json").read_bytes()
        # Explicit MSRV was added after image adoption. Keep the historically
        # admitted seed bytes/hash intact, rather than approving a new seed.
        historical_adopted_bytes = re.sub(
            rb'(?ms)^    "msrv": \{\n.*?^    \},\n', b"", adopted_bytes, count=1
        )
        seed_bytes = historical_adopted_bytes.replace(
            b'    "lockfile-release-age",\n    "devcontainer-validation"\n  ],',
            b'    "lockfile-release-age"\n  ],',
            1,
        )
        self.assertNotEqual(seed_bytes, adopted_bytes)
        self.assertEqual(
            hashlib.sha256(seed_bytes).hexdigest(),
            "7957938d108af2e6799befc95b19d12d32d1bc37f97d0bc1118e6d8889d36c73",
        )
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "seed.json"
            path.write_bytes(seed_bytes)
            trusted_seed = load_policy(path)
            for event in ("pull_request", "merge_group"):
                comparison = Comparison(event, "a" * 40, "b" * 40, "c" * 40)
                for policy in (trusted_seed, POLICY):
                    selected = {job: job in policy.selected_jobs(("prose",)) for job in policy.jobs}
                    plan: dict[str, object] = {
                        "schema": 3,
                        "repository": policy.repository,
                        "event": event,
                        "base_sha": comparison.base_sha,
                        "head_sha": comparison.head_sha,
                        "tested_sha": comparison.tested_sha,
                        "profile": "prose",
                        "profiles": ["prose"],
                        "jobs": selected,
                        "reasons": ["independent consumer prose expectation"],
                        "local_fingerprint": None,
                    }
                    needs: dict[str, dict[str, object]] = {
                        job: {"result": "success" if enabled else "skipped"}
                        for job, enabled in selected.items()
                    }
                    needs["validation-plan"] = {"result": "success"}
                    needs["devcontainer-validation"] = {
                        "result": "success",
                        "outputs": {"candidate_sha": comparison.tested_sha},
                    }
                    original = copy.deepcopy(plan)
                    verify_devcontainer_gate(
                        plan, needs, policy, comparison, expected_plan=original
                    )
                    self.assertEqual(
                        plan, original, "supplemental image must not rewrite trusted plan"
                    )
                    for receipt in (None, comparison.base_sha, comparison.head_sha, "d" * 40):
                        changed = copy.deepcopy(needs)
                        changed["devcontainer-validation"]["outputs"] = {"candidate_sha": receipt}
                        with self.subTest(
                            event=event, seed=policy is trusted_seed, receipt=receipt
                        ):
                            with self.assertRaises(ContractError):
                                verify_devcontainer_gate(
                                    plan,
                                    changed,
                                    policy,
                                    comparison,
                                    expected_plan=original,
                                )
                    for outcome in ("failure", "cancelled", "skipped"):
                        changed = copy.deepcopy(needs)
                        changed["devcontainer-validation"] = {"result": outcome}
                        if policy is POLICY and outcome == "skipped":
                            verify_devcontainer_gate(
                                plan,
                                changed,
                                policy,
                                comparison,
                                expected_plan=original,
                            )
                        else:
                            with self.assertRaises((ContractError, GateFailure)):
                                verify_devcontainer_gate(
                                    plan,
                                    changed,
                                    policy,
                                    comparison,
                                    expected_plan=original,
                                )
                    changed = copy.deepcopy(needs)
                    changed["documentation"] = {"result": "failure"}
                    with self.assertRaises(GateFailure):
                        verify_devcontainer_gate(
                            plan, changed, policy, comparison, expected_plan=original
                        )

    def test_final_image_inputs_cannot_inherit_prose_skips(self) -> None:
        dockerfile = (ROOT / ".devcontainer/Dockerfile").read_text()
        copied = []
        for line in dockerfile.splitlines():
            if line.startswith("COPY ") and not line.startswith("COPY --from="):
                copied.extend(line.split()[1:-1])
        self.assertEqual(
            set(copied),
            {
                "rust-toolchain.toml",
                ".github/automation.json",
                "scripts/shared-ci.py",
                "scripts/install-host-tools.sh",
                ".github/node-tools.json",
            },
        )
        inputs = [
            *copied,
            ".devcontainer/Dockerfile",
            ".devcontainer/devcontainer.json",
            ".devcontainer/devcontainer-lock.json",
            ".devcontainer/verify-tools.sh",
            "scripts/validation-policy.json",
            "unknown-input",
        ]
        for name in inputs:
            with self.subTest(path=name):
                self.assertEqual(path_profiles(name, (b"plain text\n",), POLICY, set()), {"full"})
        prose = path_profiles(
            POLICY.public_documentation_root + "overview.md", (b"Plain text.\n",), POLICY, set()
        )
        self.assertEqual(prose, {"prose"})
        self.assertNotIn("devcontainer-validation", POLICY.selected_jobs(tuple(prose)))
        self.assertIn("devcontainer-validation", POLICY.selected_jobs(("full",)))
        for profile in ("prose", "executable-docs", "full"):
            self.assertTrue(
                all(
                    "devcontainer" not in " ".join(command)
                    for command in POLICY.local_commands[profile]
                )
            )

    def test_recipe_exports_selected_python_tools_and_rust_before_cargo_tools(self) -> None:
        image = (ROOT / ".devcontainer/Dockerfile").read_text()
        self.assertIn(
            "FROM docker.io/library/node:24.22.1-bookworm-slim@sha256:"
            "55fb5f5a527ea2c5c4a95f963e48ef90aa38c7b346054fdc8ee9957a2b55d205",
            image,
        )
        self.assertLess(
            image.index("rustup default"), image.index('cargo "+${rust_channel}" install')
        )
        for required in (
            "COPY .github/automation.json /opt/compose-lens-tooling/.github/",
            "COPY scripts/shared-ci.py /opt/compose-lens-tooling/scripts/",
            "--destination /usr/local/bin --python-tools",
            "UV_CACHE_DIR=/opt/compose-lens-tooling/uv-cache",
            "UV_PYTHON_INSTALL_DIR=/opt/compose-lens-tooling/python",
            "chown -R vscode:vscode",
        ):
            self.assertIn(required, image)
        for retired in (
            "ARG ACTIONLINT_VERSION",
            "ARG LYCHEE_VERSION",
            "cargo install --locked --version",
        ):
            self.assertNotIn(retired, image)
        verifier = (ROOT / ".devcontainer/verify-tools.sh").read_text()
        embedded = re.search(r"<<\s*'PYTHON'\n(?P<body>[\s\S]*?)\nPYTHON(?:\n|$)", verifier)
        if embedded is None:
            self.fail("lifecycle verifier must execute its selected-authority Python probe")
        body = embedded["body"]
        compile(body, ".devcontainer/verify-tools.sh:python", "exec")
        metadata = tomllib.loads(
            (Path(shared_module_file).resolve().parents[2] / "pyproject.toml").read_text()
        )
        expected = {"uv": metadata["tool"]["uv"]["required-version"][2:], "node": "24.22.1"}
        for name in ("ruff", "ty"):
            expected[name] = next(
                value.split("==", 1)[1]
                for value in metadata["dependency-groups"]["dev"]
                if value.startswith(name + "==")
            )
        with tempfile.TemporaryDirectory() as temporary:
            tooling = Path(temporary)
            (tooling / ".github").mkdir()
            (tooling / ".github/automation.json").write_text(json.dumps(MANIFEST))
            project = tooling / "target/boxferry-automation" / MANIFEST["revision"] / "automation"
            project.mkdir(parents=True)
            (project / "pyproject.toml").write_text(
                (Path(shared_module_file).resolve().parents[2] / "pyproject.toml").read_text()
            )

            def executable(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
                name = argv[0]
                if name == "python3":
                    self.assertEqual(
                        argv[1:],
                        [
                            "/opt/compose-lens-file-tools/boxferry-node-tools.py",
                            "image-node-tool",
                            "--repository-root",
                            str(ROOT),
                            "--cwd",
                            str(ROOT),
                            "prettier",
                            "--version",
                        ],
                    )
                    return subprocess.CompletedProcess(argv, 0, "", "")
                if name == "rustup":
                    return subprocess.CompletedProcess(
                        argv, 0, "rustc " + argv[2] + " (test)\n", ""
                    )
                version = (
                    ("v" + expected[name]) if name == "node" else (name + " " + expected[name])
                )
                return subprocess.CompletedProcess(argv, 0, version + "\n", "")

            with (
                patch.object(sys, "argv", ["verify-tools", str(ROOT), str(tooling)]),
                patch("subprocess.run", executable),
            ):
                exec(compile(body, "verify-tools", "exec"), {"__name__": "__main__"})
                expected["ruff"] = "0.0.0"
                with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    exec(compile(body, "verify-tools", "exec"), {"__name__": "__main__"})
            (tooling / ".github/automation.json").write_text(
                json.dumps({**MANIFEST, "revision": "a" * 40})
            )
            with (
                patch.object(sys, "argv", ["verify-tools", str(ROOT), str(tooling)]),
                patch("subprocess.run") as invoked,
                self.assertRaises(SystemExit),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                exec(compile(body, "verify-tools", "exec"), {"__name__": "__main__"})
            invoked.assert_not_called()

    def test_ordinary_local_gate_does_not_require_image_storage_or_privilege(self) -> None:
        script = (ROOT / "scripts/check-all.sh").read_text()
        for value in ("devcontainer-local", "--outer-mode", "graphroot", "sudo"):
            self.assertNotIn(value, script)
        self.assertIn("--task api-development", script)
        self.assertIn("scripts/test-provider-python-bootstrap.sh", script)
        self.assertNotIn("BOXFERRY_OUTER_MODE", script)

    def test_api_purpose_and_release_receipts_are_bound(self) -> None:
        ci = (ROOT / ".github/workflows/ci.yml").read_text()
        release = (ROOT / ".github/workflows/release.yml").read_text()
        for value in (
            "default: published",
            "api_purpose: ${{ inputs.api_purpose || 'development' }}",
            'test "${PUBLISHED_API_CANDIDATE_SHA}" = "${GITHUB_SHA}"',
        ):
            self.assertIn(value, ci)
        self.assertIn("api_purpose: published", release)
        self.assertIn("needs.crate-preparation.result == 'success'", release)
        self.assertEqual(
            release.count("uses: ./_automation/.github/actions/shared-crate-publish"), 1
        )
        self.assertNotIn("cargo publish --locked", release)
        command = POLICY.task("api-development").commands[0]
        self.assertIn("--release-type", command)
        self.assertEqual(command.count("--repository"), 1)
        self.assertEqual(command[command.index("--repository") + 1], "Strukturpiloten/compose-lens")

    def test_release_inventory_delegates_actual_gate_receipts_read_only(self) -> None:
        workflow = yaml.load(
            (ROOT / ".github/workflows/release.yml").read_text(), Loader=yaml.BaseLoader
        )
        jobs = workflow["jobs"]
        inventory = jobs["crate-preparation"]
        self.assertEqual(inventory["needs"], "release-gate")
        self.assertEqual(
            inventory["if"],
            "github.repository == 'Strukturpiloten/compose-lens' && "
            "needs.release-gate.result == 'success'",
        )
        self.assertEqual(inventory["permissions"], {"contents": "read"})
        self.assertEqual(
            inventory["uses"],
            "Strukturpiloten/boxferry/.github/workflows/shared-release-inventory.yml@"
            + MANIFEST["revision"],
        )
        self.assertEqual(
            inventory["with"],
            {
                "candidate_sha": "${{ github.sha }}",
                "automation_sha": MANIFEST["revision"],
                "policy_sha": "${{ github.sha }}",
                "config_path": "scripts/release-policy.json",
                "validation_sha": "${{ needs.release-gate.outputs.candidate_sha }}",
                "validation_result": "${{ needs.release-gate.result }}",
                "published_api_candidate_sha": (
                    "${{ needs.release-gate.outputs.published_api_candidate_sha }}"
                ),
            },
        )
        self.assertEqual(set(inventory), {"name", "needs", "if", "permissions", "uses", "with"})
        gate = jobs["release-gate"]
        self.assertEqual(gate["if"], "always()")
        self.assertEqual(
            gate["needs"],
            [
                "provider-config-conformance",
                "deterministic-validation",
                "release-metadata-validation",
            ],
        )
        self.assertEqual(gate["with"]["needs_json"], "${{ toJSON(needs) }}")
        self.assertEqual(jobs["deterministic-validation"]["with"], {"api_purpose": "published"})
        self.assertEqual(jobs["release"]["needs"], ["release-gate", "crate-preparation"])
        policy = json.loads((ROOT / "scripts/release-policy.json").read_text())
        self.assertEqual(policy["packages"], ["compose-lens"])
        self.assertEqual(policy["required_jobs"], gate["needs"])
        self.assertIs(policy["publication_enabled"], True)

    def test_qualification_recipe_reuses_the_local_canonical_tool_launcher(self) -> None:
        dockerfile = (ROOT / ".devcontainer/Dockerfile").read_text()
        images = re.findall(r"# release: ([^\n]+)\nFROM ([^\s]+)", dockerfile)
        self.assertEqual(len(images), 2)
        for release, reference in images:
            self.assertRegex(release, r"^[0-9]+\.[0-9]+\.[0-9]+-[^\s]+$")
            self.assertRegex(reference, r"@sha256:[a-f0-9]{64}$")
        self.assertIn(
            "COPY scripts/install-host-tools.sh /opt/compose-lens-tooling/scripts/", dockerfile
        )
        self.assertIn(
            "bash /opt/compose-lens-tooling/scripts/install-host-tools.sh /usr/local/bin;",
            dockerfile,
        )
        self.assertNotIn("install-file-tools.sh", dockerfile)
        self.assertIn("--destination /usr/local/bin --python-tools;", dockerfile)

    def test_compatibility_entrypoint_has_no_independent_tool_inventory(self) -> None:
        compatibility = (ROOT / "scripts/install-file-tools.sh").read_text()
        self.assertIn('exec bash "${script_directory}/install-host-tools.sh" "$@"', compatibility)
        host = (ROOT / "scripts/install-host-tools.sh").read_text()
        for name, source in (("compatibility", compatibility), ("canonical", host)):
            with self.subTest(wrapper=name):
                for retired in ("renovate:", "_version=", "_checksum=", "curl", "https://"):
                    self.assertNotIn(retired, source)
        self.assertIn("--tools tombi shfmt shellcheck hadolint actionlint lychee", host)

    def test_retired_installer_owner_is_absent_without_freezing_shared_tool_updates(self) -> None:
        config = json.loads((ROOT / ".github/renovate.json").read_text())
        owners = [
            manager
            for manager in config["customManagers"]
            if any("install-file-tools" in value for value in manager["managerFilePatterns"])
        ]
        self.assertEqual(owners, [])
        holds = [
            rule
            for rule in config["packageRules"]
            if rule.get("matchFileNames") == [".devcontainer/**"]
        ]
        self.assertEqual(len(holds), 1)
        hold = holds[0]
        self.assertEqual(hold["matchFileNames"], [".devcontainer/**"])
        self.assertIs(hold["enabled"], False)
        self.assertIs(hold["dependencyDashboardApproval"], False)
        self.assertNotIn("matchPackageNames", hold)
        self.assertNotIn("Cargo.toml", hold["matchFileNames"])
        host = (ROOT / "scripts/install-host-tools.sh").read_text()
        self.assertIn('shared-ci.py" tools', host)
        self.assertNotIn("install-file-tools.sh", host)
        ci = (ROOT / ".github/workflows/ci.yml").read_text()
        self.assertIn("bash scripts/install-host-tools.sh", ci)
        self.assertNotIn("bash scripts/install-file-tools.sh", ci)

    def test_local_and_compatibility_wrappers_forward_the_actual_selected_tools(self) -> None:
        with tempfile.TemporaryDirectory(prefix="compose tools ") as temporary:
            fixture = Path(temporary)
            scripts = fixture / "scripts"
            scripts.mkdir()
            wrapper = scripts / "install-host-tools.sh"
            shutil.copyfile(ROOT / "scripts/install-host-tools.sh", wrapper)
            compatibility = scripts / "install-file-tools.sh"
            shutil.copyfile(ROOT / "scripts/install-file-tools.sh", compatibility)
            binary = fixture / "bin"
            binary.mkdir()
            interpreter = binary / "python3"
            interpreter.write_text(
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                "from pathlib import Path\n"
                "from unittest.mock import patch\n"
                "from boxferry_ci import tooling\n"
                "Path(os.environ['ARGV_LOG']).write_text(json.dumps(sys.argv[1:]))\n"
                "def install(destination, tools):\n"
                "    Path(os.environ['INSTALL_LOG']).write_text(json.dumps({'destination': str(destination), 'tools': list(tools)}))\n"
                "    if os.environ.get('TOOL_FAILURE'): raise tooling.ToolError('synthetic installation refusal')\n"
                "    return []\n"
                "with patch.object(tooling, 'install', install): status = tooling.main(sys.argv[3:])\n"
                "raise SystemExit(int(os.environ.get('FORCE_STATUS', status)))\n"
            )
            interpreter.chmod(0o755)
            argv_log = fixture / "argv.json"
            install_log = fixture / "install.json"
            environment = {
                **os.environ,
                "PATH": str(binary) + os.pathsep + os.environ["PATH"],
                "ARGV_LOG": str(argv_log),
                "INSTALL_LOG": str(install_log),
            }
            for entrypoint, arguments, destination in (
                (wrapper, [], "/usr/local/bin"),
                (
                    wrapper,
                    [str(fixture / "destination spaces")],
                    str(fixture / "destination spaces"),
                ),
                (compatibility, [], "/usr/local/bin"),
                (
                    compatibility,
                    [str(fixture / "destination spaces")],
                    str(fixture / "destination spaces"),
                ),
            ):
                with self.subTest(entrypoint=entrypoint.name, arguments=arguments):
                    result = subprocess.run(
                        ["/bin/bash", str(entrypoint), *arguments],
                        env=environment,
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=20,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(
                        json.loads(argv_log.read_text()),
                        [
                            str(scripts / "shared-ci.py"),
                            "tools",
                            "--destination",
                            destination,
                            "--tools",
                            *shared_tooling.WEBSITE,
                        ],
                    )
                    self.assertEqual(
                        json.loads(install_log.read_text()),
                        {"destination": destination, "tools": list(shared_tooling.WEBSITE)},
                    )
            refused = subprocess.run(
                ["/bin/bash", str(compatibility)],
                env={**environment, "TOOL_FAILURE": "1"},
                capture_output=True,
                text=True,
                check=False,
                timeout=20,
            )
            self.assertEqual(refused.returncode, 2)
            self.assertIn("Canonical tool installation failed", refused.stderr)
            failed = subprocess.run(
                ["/bin/bash", str(compatibility)],
                env={**environment, "FORCE_STATUS": "23"},
                capture_output=True,
                text=True,
                check=False,
                timeout=20,
            )
            self.assertEqual(failed.returncode, 23)
            argv_log.unlink()
            invalid = subprocess.run(
                ["/bin/bash", str(compatibility), "one", "two"],
                env=environment,
                capture_output=True,
                text=True,
                check=False,
                timeout=20,
            )
            self.assertEqual(invalid.returncode, 2)
            self.assertFalse(argv_log.exists())

    def test_hosted_actionlint_checks_workflows_after_installing_the_pinned_tool(self) -> None:
        workflow = (ROOT / ".github/workflows/ci.yml").read_text()
        documentation = workflow.split("  documentation:\n", 1)[1].split(
            "  lockfile-release-age:\n", 1
        )[0]
        install = documentation.index("bash scripts/install-host-tools.sh")
        set_path = documentation.index(
            '"${RUNNER_TEMP}/compose-lens-file-tools" >> "${GITHUB_PATH}"'
        )
        lint = documentation.index("        run: actionlint\n")
        contracts = documentation.index(
            "uv run --locked --project _automation/automation python "
            "_automation/scripts/test-workflow-lint.py"
        )
        self.assertLess(install, set_path)
        self.assertLess(set_path, lint)
        self.assertLess(lint, contracts)
        self.assertNotIn("continue-on-error", documentation)
        self.assertNotIn("actionlint -ignore", documentation)

    def test_hosted_node_uses_selected_authority_and_preserves_cache(self) -> None:
        workflow = (ROOT / ".github/workflows/ci.yml").read_text()
        documentation = workflow.split("  documentation:\n", 1)[1].split(
            "  lockfile-release-age:\n", 1
        )[0]
        steps = re.split(r"(?m)^      - name: ", documentation)[1:]
        checkout = next(
            i
            for i, step in enumerate(steps)
            if step.startswith("Check out immutable shared automation\n")
        )
        python = next(
            i
            for i, step in enumerate(steps)
            if "uses: ./_automation/.github/actions/shared-python\n" in step
        )
        node = next(
            i
            for i, step in enumerate(steps)
            if "uses: ./_automation/.github/actions/shared-node\n" in step
        )
        npm = next(
            i
            for i, step in enumerate(steps)
            if "bash scripts/node-tool.sh prettier --version\n" in step
        )
        self.assertLess(checkout, python)
        self.assertLess(python, node)
        self.assertLess(node, npm)
        self.assertEqual(
            sum("uses: ./_automation/.github/actions/shared-python\n" in step for step in steps), 1
        )
        self.assertEqual(
            sum("uses: ./_automation/.github/actions/shared-node\n" in step for step in steps), 1
        )
        self.assertIn("ref: " + MANIFEST["revision"] + "\n", steps[checkout])
        self.assertIn("automation-sha: " + MANIFEST["revision"] + "\n", steps[node])
        self.assertIn("cache: npm\n", steps[node])
        self.assertIn("cache-dependency-path: _automation/package-lock.json\n", steps[node])
        self.assertFalse((ROOT / "package-lock.json").exists())
        self.assertFalse((ROOT / "package.json").exists())
        self.assertNotIn("/node_modules/.bin", documentation)
        self.assertNotRegex(workflow, r"(?m)^\s+node-version:")
        self.assertNotIn("uses: actions/setup-node@", workflow)
        self.assertNotIn("# renovate: datasource=node-version depName=node", workflow)

    def test_third_party_age_and_whole_first_party_exception_live_centrally(self) -> None:
        assert shared_module_file is not None
        shared = Path(shared_module_file).resolve().parents[3]
        common = json.loads((shared / "renovate-presets/common.json").read_text())
        rust = json.loads((shared / "renovate-presets/rust.json").read_text())
        self.assertEqual(common["minimumReleaseAge"], "3 days")
        rules = [rule for rule in rust["packageRules"] if rule.get("minimumReleaseAge") == "0 days"]
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["matchManagers"], ["cargo"])
        self.assertEqual(rules[0]["matchDatasources"], ["crate"])
        self.assertTrue(
            {"compose-lens", "podman-lens", "quadlet-lens", "docker-lens", "kubernetes-lens"}
            <= set(rules[0]["matchPackageNames"])
        )

    def test_fixed_native_targets_retain_discovery_without_an_update_route(self) -> None:
        config = json.loads((ROOT / ".github/renovate.json").read_text())
        native_paths = {
            "conformance/provider-config-matrix.toml",
            ".github/workflows/provider-conformance.yml",
        }
        disabled = [
            rule
            for rule in config["packageRules"]
            if rule.get("enabled") is False
            and native_paths.intersection(rule.get("matchFileNames", []))
        ]
        self.assertEqual(len(disabled), 2)
        rules = [rule for rule in disabled if rule.get("matchManagers") == ["custom.regex"]]
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["matchManagers"], ["custom.regex"])
        self.assertEqual(
            set(rules[0]["matchFileNames"]),
            {
                "conformance/provider-config-matrix.toml",
                ".github/workflows/provider-conformance.yml",
            },
        )
        self.assertIs(rules[0]["dependencyDashboardApproval"], False)
        native = [
            {key: value for key, value in rule.items() if key != "description"}
            for rule in disabled
            if rule.get("matchManagers") == ["github-actions"]
        ]
        self.assertEqual(
            native,
            [
                {
                    "matchManagers": ["github-actions"],
                    "matchDatasources": ["github-releases"],
                    "matchPackageNames": ["actions/python-versions"],
                    "matchDepTypes": ["uses-with"],
                    "matchFileNames": [".github/workflows/provider-conformance.yml"],
                    "enabled": False,
                    "dependencyDashboardApproval": False,
                }
            ],
        )
        for description in (
            "Discover fixed provider-conformance Python bootstrap pins",
            "Track the reviewed Python bootstrap runtime across the provider matrix and runner",
        ):
            managers = [
                manager
                for manager in config["customManagers"]
                if manager["description"] == description
            ]
            self.assertEqual(len(managers), 1)
            manager = managers[0]
            observed = []
            for expression in manager["matchStrings"]:
                pattern = re.sub(r"\(\?<([A-Za-z_]\w*)>", r"(?P<\1>", expression)
                for name in (
                    "conformance/provider-config-matrix.toml",
                    ".github/workflows/provider-conformance.yml",
                ):
                    if any(
                        re.search(pattern[1:-1], name) for pattern in manager["managerFilePatterns"]
                    ):
                        observed.extend(
                            match.groupdict()
                            for match in re.finditer(pattern, (ROOT / name).read_text())
                        )
            self.assertTrue(observed, description)

    def test_custom_runner_discovery_keeps_only_the_fixed_annotated_matrix(self) -> None:
        config = json.loads((ROOT / ".github/renovate.json").read_text())
        owners = [
            manager
            for manager in config["customManagers"]
            if manager.get("description") == "Track fixed GitHub-hosted runner environments"
        ]
        self.assertEqual(len(owners), 1)
        owner = owners[0]
        self.assertEqual(owner["datasourceTemplate"], "github-runners")
        self.assertEqual(len(owner["matchStrings"]), 1)
        expression = owner["matchStrings"][0]
        self.assertNotIn("runs-on:", expression)
        pattern = re.sub(r"\(\?<([A-Za-z_]\w*)>", r"(?P<\1>", expression)
        provider = (ROOT / ".github/workflows/provider-conformance.yml").read_text()
        discovered = [match.groupdict() for match in re.finditer(pattern, provider)]
        self.assertEqual(len(discovered), 1)
        self.assertIn(
            "- " + discovered[0]["depName"] + "-" + discovered[0]["currentValue"], provider
        )
        workflow = (ROOT / ".github/workflows/ci.yml").read_text()
        self.assertEqual(list(re.finditer(pattern, workflow)), [])

    def test_native_contract_requires_an_explicit_verified_cache_without_acquisition(self) -> None:
        from boxferry_ci import renovate_runtime

        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(renovate_runtime, "_verify") as verify,
            patch.object(renovate_runtime, "run_command") as command,
        ):
            root = Path(temporary)
            for runtime in (root / "absent", root):
                with self.subTest(runtime=runtime), self.assertRaises(ValueError):
                    verify_cached_native_node_owner(runtime)
            (root / "source-image.txt").write_text("synthetic mismatched identity")
            with self.assertRaises(ValueError):
                verify_cached_native_node_owner(root)
            verify.assert_not_called()
            command.assert_not_called()

    def test_planner_regressions_and_mocked_gate(self) -> None:
        for command in (
            [sys.executable, "scripts/test-validation-plan.py"],
            ["bash", "scripts/test-check-all.sh"],
        ):
            result = subprocess.run(
                command, cwd=ROOT, capture_output=True, text=True, timeout=60, check=False
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def verify_cached_native_node_owner(runtime: Path) -> dict[str, object]:
    """Explicit native proof; consume a verified cache and never acquire one."""
    assert shared_module_file is not None
    selected = Path(shared_module_file).resolve().parents[3]
    from boxferry_ci import renovate_runtime

    pin, version = renovate_runtime._pin(selected / "automation/renovate-runtime.json")
    if runtime.is_symlink() or not runtime.is_dir():
        raise ValueError(
            "provide a previously verified BOXFERRY_RENOVATE_PACKAGE; this check never acquires a runtime"
        )
    marker = runtime / "source-image.txt"
    if marker.is_symlink() or not marker.is_file():
        raise ValueError("cached Renovate image lacks its immutable selected-source identity")
    with marker.open("rb") as stream:
        identity = stream.read(4097)
    if len(identity) > 4096 or identity.decode("utf-8").strip() != pin:
        raise ValueError("cached Renovate image must match the selected immutable source")
    renovate_runtime._verify(runtime, version, renovate_runtime.run_command)
    node = shutil.which("node")
    if node is None:
        raise ValueError("the selected Node executable is required for native contract evidence")
    script = r"""
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { pathToFileURL } from 'node:url';

const [runtimeArg, sourceArg, selectedArg, outputArg] = process.argv.slice(1);
const [runtime, source, selected, output] = [runtimeArg, sourceArg, selectedArg, outputArg].map(value => path.resolve(value));
const NL = String.fromCharCode(10);
const load = async name => import(pathToFileURL(path.join(runtime, 'dist', name)));
const pin = JSON.parse(fs.readFileSync(path.join(selected, 'automation/renovate-runtime.json'), 'utf8')).image;
assert.equal(fs.readFileSync(path.join(runtime, 'source-image.txt'), 'utf8').trim(), pin);
const version = JSON.parse(fs.readFileSync(path.join(runtime, 'package.json'), 'utf8')).version;
assert.equal(version, pin.split(':').slice(-2)[0].split('@')[0]);
const { init } = await load('logger/index.js');
await init();
const { regexEngineStatus } = await load('util/regex.js');
assert.equal(regexEngineStatus.type, 'available');
const { GlobalConfig } = await load('config/global.js');
const scratch = path.join(path.dirname(output), 'native-node-scratch');
fs.mkdirSync(scratch, { recursive: true });
GlobalConfig.set({ localDir: scratch, cacheDir: scratch, baseDir: source });
const { extractPackageFile: actions } = await load('modules/manager/github-actions/extract.js');
const { extractPackageFile: regex } = await load('modules/manager/custom/regex/index.js');
const { applyPackageRules } = await load('util/package-rules/index.js');
const { doAutoReplace } = await load('workers/repository/update/branch/auto-replace.js');
const normalizerModule = 'workers/repository/extract/manager-files.js';
const { normalizeDepNames } = await load(normalizerModule);
const normalizerSha256 = createHash('sha256').update(fs.readFileSync(path.join(runtime, 'dist', normalizerModule))).digest('hex');
const { matchRegexOrGlob } = await load('util/string-match.js');
const { resolveConfigPresets } = await load('config/presets/index.js');
const common = JSON.parse(fs.readFileSync(path.join(selected, 'renovate-presets/common.json'), 'utf8'));
const rust = JSON.parse(fs.readFileSync(path.join(selected, 'renovate-presets/rust.json'), 'utf8'));
const local = JSON.parse(fs.readFileSync(path.join(source, '.github/renovate.json'), 'utf8'));
const { config: base } = await resolveConfigPresets(common);
const config = {
  ...base, ...local,
  customManagers: [...base.customManagers, ...local.customManagers],
  packageRules: [...base.packageRules, ...rust.packageRules, ...local.packageRules],
};
// Test real Cargo extraction and effective grouping without registry lookups.
const { extractPackageFile: cargo } = await load('modules/manager/cargo/extract.js');
const manifest = fs.readFileSync(path.join(source, 'Cargo.toml'), 'utf8');
const cargoRows = (await cargo(manifest, 'Cargo.toml', {}))?.deps ?? [];
const yamlGrouping = [];
for (const name of ['yaml-edit', 'serde_json', 'sha2', 'toml']) {
  const dep = cargoRows.find(row => row.depName === name);
  assert.ok(dep, `Cargo extraction must retain ${name}`);
  for (const updateType of ['major', 'minor', 'patch', 'pin', 'digest', 'pinDigest']) {
    const dependency = { ...dep, manager: 'cargo', datasource: 'crate', packageName: name, packageFile: 'Cargo.toml', updateType };
    const inherited = await applyPackageRules({ ...config, ...dependency, packageRules: [...base.packageRules, ...rust.packageRules] });
    const effective = await applyPackageRules({ ...config, ...dependency });
    if (name === 'yaml-edit') {
      assert.equal(effective.groupName, 'YAML backend');
      assert.equal(effective.groupSlug, 'yaml-backend');
    } else {
      assert.equal(effective.groupName, inherited.groupName, name);
      if (updateType !== 'major') assert.equal(effective.groupName, 'Rust dependencies', name);
    }
    for (const key of ['minimumReleaseAge', 'minimumReleaseAgeBehaviour', 'automerge', 'dependencyDashboardApproval', 'enabled', 'rangeStrategy', 'internalChecksFilter']) {
      assert.deepEqual(effective[key], inherited[key], `${name}: ${key}`);
    }
    assert.equal(effective.minimumReleaseAge, '3 days', name);
    assert.equal(effective.enabled === false, false, name);
    yamlGrouping.push({ name, updateType, groupName: effective.groupName ?? null, groupSlug: effective.groupSlug ?? null, minimumReleaseAge: effective.minimumReleaseAge });
  }
}
for (const dependency of [
  { manager: 'cargo', datasource: 'crate', packageName: 'yaml-edit-extra' },
  { manager: 'custom.regex', datasource: 'crate', packageName: 'yaml-edit' },
  { manager: 'cargo', datasource: 'npm', packageName: 'yaml-edit' },
]) {
  const effective = await applyPackageRules({ ...config, ...dependency, packageFile: 'Cargo.toml', updateType: 'patch' });
  assert.notEqual(effective.groupName, 'YAML backend', JSON.stringify(dependency));
}
const fileName = '.github/workflows/ci.yml';
const workflow = fs.readFileSync(path.join(source, fileName), 'utf8');
const declared = workflow.split(NL).filter(line => line.trim().startsWith('node-version:'));
assert.equal(declared.length, 0, 'consumer must not retain an independent Node input');
const extracted = await actions(workflow, fileName, config['github-actions'] ?? {});
const nativeRows = (extracted?.deps ?? []).filter(dep => dep.packageName === 'actions/node-versions');
const customRows = [];
for (const manager of config.customManagers) {
  if (manager.customType !== 'regex' || !(manager.managerFilePatterns ?? []).some(pattern => matchRegexOrGlob(fileName, pattern))) continue;
  for (const dep of regex(workflow, fileName, manager)?.deps ?? []) {
    if ((dep.packageName ?? dep.depName) === 'node' && dep.datasource === 'node-version') customRows.push(dep);
  }
}
assert.equal(nativeRows.length, 0, 'actual local shared-node caller must produce zero native Node-version rows');
assert.equal(customRows.length, 0, 'actual local shared-node caller must produce zero custom Node-version rows');
const active = [];
for (const dep of [...nativeRows, ...customRows]) {
  const effective = await applyPackageRules({ ...config, ...dep, packageFile: fileName, packageName: dep.packageName ?? dep.depName, updateType: 'patch' });
  if (effective.enabled !== false && !dep.skipReason) active.push(dep);
}
assert.equal(active.length, 0, 'consumer must have no independent Node lookup route');
// Raw native/custom rows are retained even when a narrow rule disables their update route.
// This proves fixed discovery and Action-SHA eligibility independently.
async function ownership(contents, file, configuration = config, updateType = 'patch') {
  const found = [];
  async function retain(dependency, manager) {
    const rawDependency = { ...dependency };
    normalizeDepNames(dependency);
    const effective = await applyPackageRules({ ...configuration, ...dependency, manager, packageFile: file, updateType });
    found.push({ ...(dependency.depName === 'cargo-llvm-cov' ? { rawDependency, normalizedDependency: dependency, effectiveConfiguration: effective } : {}), manager, depName: dependency.depName, packageName: dependency.packageName,
      depType: dependency.depType, datasource: dependency.datasource,
      currentValue: dependency.currentValue, currentDigest: dependency.currentDigest,
      groupName: effective.groupName ?? null,
      skipReason: effective.skipReason, enabled: effective.enabled !== false,
      automerge: effective.automerge, approval: effective.dependencyDashboardApproval,
      minimumReleaseAge: effective.minimumReleaseAge,
      minimumReleaseAgeBehaviour: effective.minimumReleaseAgeBehaviour });
  }
  if ((!configuration.enabledManagers || configuration.enabledManagers.includes('github-actions')) && configuration['github-actions']?.enabled !== false) {
    for (const dependency of (await actions(contents, file, configuration['github-actions'] ?? {}))?.deps ?? []) await retain(dependency, 'github-actions');
  }
  if (!configuration.enabledManagers || configuration.enabledManagers.includes('custom.regex')) {
    for (const manager of configuration.customManagers) {
      if (manager.customType !== 'regex' || manager.enabled === false || !(manager.managerFilePatterns ?? []).some(pattern => matchRegexOrGlob(file, pattern))) continue;
      for (const dependency of regex(contents, file, manager)?.deps ?? []) await retain(dependency, manager.customType);
    }
  }
  return found;
}
const runnerRows = rows => rows.filter(row => row.datasource === 'github-runners');
const nativePythonRows = rows => rows.filter(row => row.manager === 'github-actions' && row.datasource === 'github-releases' && row.packageName === 'actions/python-versions' && row.depType === 'uses-with');
const actionRows = rows => rows.filter(row => row.manager === 'github-actions' && row.depType === 'action' && /^[a-f0-9]{40}$/.test(row.currentDigest ?? ''));
function ordinaryPolicy(row) {
  assert.equal(row.enabled, true, 'ordinary update must remain enabled');
  assert.equal(row.automerge, true);
  assert.equal(row.approval, false);
  assert.equal(row.minimumReleaseAge, '3 days');
}
function uniqueLiteralRunners(contents, rows) {
  const labels = [...contents.matchAll(/^\s+runs-on:\s*["']?((?:ubuntu|macos|windows)-[A-Za-z0-9.-]+)["']?\s*$/gm)].map(match => match[1]);
  assert.ok(labels.length > 0, 'positive runner control needs actual literal declarations');
  const runners = runnerRows(rows);
  assert.equal(runners.length, labels.length, 'each literal runner must have one discovered owner');
  assert.ok(runners.every(row => row.manager === 'github-actions'), 'literal runners must have only their native owner');
  assert.deepEqual(runners.map(row => row.depName + '-' + row.currentValue).sort(), labels.sort());
  for (const row of runners) ordinaryPolicy(row);
  return runners;
}
const providerFile = '.github/workflows/provider-conformance.yml';
const ordinaryRunnerFiles = [];
for (const file of fs.readdirSync(path.join(source, '.github/workflows')).filter(name => /\.ya?ml$/.test(name)).sort()) {
  const filePath = '.github/workflows/' + file;
  if (filePath === providerFile) continue;
  const contents = fs.readFileSync(path.join(source, filePath), 'utf8');
  if (!/^\s+runs-on:\s*["']?(?:ubuntu|macos|windows)-[A-Za-z0-9.-]+["']?\s*$/m.test(contents)) continue;
  const rows = await ownership(contents, filePath);
  ordinaryRunnerFiles.push({ file: filePath, rows: uniqueLiteralRunners(contents, rows) });
}
assert.ok(ordinaryRunnerFiles.some(file => file.file === fileName));
const provider = fs.readFileSync(path.join(source, providerFile), 'utf8');
function fixedProvider(rows) {
  const nativePython = nativePythonRows(rows);
  const customPython = rows.filter(row => row.manager === 'regex' && row.datasource === 'python-version' && row.depName === 'python');
  assert.equal(nativePython.length, 1, 'fixed provider native Python must remain discoverable');
  assert.equal(nativePython[0].enabled, false, 'fixed provider native Python must not update');
  assert.equal(customPython.length, 1, 'fixed provider custom Python must remain discoverable');
  assert.equal(customPython[0].enabled, false);
  assert.equal(nativePython[0].currentValue, customPython[0].currentValue);
  const matrix = runnerRows(rows).filter(row => row.manager === 'regex');
  assert.equal(matrix.length, 1, 'annotated provider matrix must retain its one discovery owner');
  assert.equal(matrix[0].manager, 'regex');
  assert.equal(matrix[0].enabled, false);
  const literal = uniqueLiteralRunners(provider, rows.filter(row => row !== matrix[0]));
  const actions = actionRows(rows);
  const declared = [...provider.matchAll(/^\s+uses:\s+[^\s]+@([a-f0-9]{40})\s/gm)];
  assert.equal(actions.length, declared.length, 'every provider Action SHA must remain discoverable');
  assert.ok(actions.length > 0);
  for (const row of actions) ordinaryPolicy(row);
  assert.equal(actions.filter(row => row.depName === 'actions/setup-python').length, 1);
  return { nativePython, customPython, matrix, literal, actions };
}
const providerOwnership = fixedProvider(await ownership(provider, providerFile));
// Only the path changes in this inert source fixture: ordinary setup-python remains automatic.
const ordinaryPythonFile = '.github/workflows/ordinary-python-owner-fixture.yml';
const ordinaryPython = nativePythonRows(await ownership(provider, ordinaryPythonFile));
assert.equal(ordinaryPython.length, 1);
ordinaryPolicy(ordinaryPython[0]);
const fixedNativeRule = config.packageRules.find(rule => rule.matchManagers?.includes('github-actions') && rule.matchPackageNames?.includes('actions/python-versions') && rule.matchFileNames?.includes(providerFile));
assert.ok(fixedNativeRule);
const withoutNativeHold = { ...config, packageRules: config.packageRules.filter(rule => rule !== fixedNativeRule) };
const reopenedProvider = await ownership(provider, providerFile, withoutNativeHold);
assert.equal(nativePythonRows(reopenedProvider)[0].enabled, true);
assert.throws(() => fixedProvider(reopenedProvider), /fixed provider native Python must not update/);
const customHold = config.packageRules.find(rule => rule.enabled === false && rule.matchManagers?.includes('custom.regex') && rule.matchFileNames?.includes(providerFile));
assert.ok(customHold);
const broadHold = { ...config, packageRules: config.packageRules.map(rule => rule === customHold ? { ...rule, matchManagers: ['custom.regex', 'github-actions'] } : rule) };
const broadlyBlocked = await ownership(provider, providerFile, broadHold);
assert.ok(actionRows(broadlyBlocked).some(row => !row.enabled));
assert.throws(() => fixedProvider(broadlyBlocked), /ordinary update must remain enabled/);
const matrixOwner = config.customManagers.find(manager => manager.description === 'Track fixed GitHub-hosted runner environments');
assert.ok(matrixOwner);
const withoutMatrix = { ...config, customManagers: config.customManagers.filter(manager => manager !== matrixOwner) };
const lostMatrix = await ownership(provider, providerFile, withoutMatrix);
assert.deepEqual(runnerRows(lostMatrix), providerOwnership.literal);
assert.throws(() => fixedProvider(lostMatrix), /annotated provider matrix must retain/);
// Deliberately reintroduce the retired overlapping pattern as a negative configuration fixture.
const overlappingLiteral = String.raw`(?:^|\n)\s*runs-on:\s*(?<depName>ubuntu)-(?<currentValue>[0-9]+(?:\.[0-9]+)?(?:-[a-z0-9]+)*)\s*(?:\n|$)`;
const duplicateOwners = { ...config, customManagers: config.customManagers.map(manager => manager === matrixOwner ? { ...manager, matchStrings: [overlappingLiteral, ...manager.matchStrings] } : manager) };
const duplicateRunners = await ownership(workflow, fileName, duplicateOwners);
assert.throws(() => uniqueLiteralRunners(workflow, duplicateRunners), /one discovered owner/);
const disabledNative = { ...config, 'github-actions': { ...config['github-actions'], enabled: false } };
const absentRunners = await ownership(workflow, fileName, disabledNative);
assert.throws(() => uniqueLiteralRunners(workflow, absentRunners), /one discovered owner/);
const ownerControls = {
  ordinaryRunnerFiles, providerOwnership, ordinaryPython,
  negativeCases: ['missing fixed native Python exclusion', 'overbroad exclusion blocks Action SHA updates', 'removed annotated matrix owner', 'duplicate literal runner owner', 'disabled native runner owner'],
  rejectedDuplicateRunnerRows: runnerRows(duplicateRunners),
  rejectedBroadProviderActionRows: actionRows(broadlyBlocked),
  retainedMatrixDiscoveryRows: providerOwnership.matrix,
};
// The existing Dockerfile ARG is the single coverage version authority.
const coverageFile = '.devcontainer/Dockerfile';
const coverageSource = fs.readFileSync(path.join(source, coverageFile), 'utf8');
const coverageOwners = [];
for (const manager of config.customManagers) {
  if (!(manager.managerFilePatterns ?? []).some(pattern => matchRegexOrGlob(coverageFile, pattern))) continue;
  const dependencies = regex(coverageSource, coverageFile, manager)?.deps ?? [];
  for (const [index, dependency] of dependencies.entries())
    if (dependency.depName === 'cargo-llvm-cov') coverageOwners.push({ manager, dependency, index });
}
assert.equal(coverageOwners.length, 1, 'coverage ARG needs exactly one native extraction owner');
const { manager: coverageManager, dependency: coverageDependency, index: coverageIndex } = coverageOwners[0];
const nextCoverage = '99.7.3';
const coverageUpdated = await doAutoReplace({ ...coverageManager, ...coverageDependency,
  manager: 'regex', depIndex: coverageIndex, packageFile: coverageFile, newValue: nextCoverage }, coverageSource, false);
assert.equal(coverageUpdated, coverageSource.replace('ARG CARGO_LLVM_COV_VERSION=' + coverageDependency.currentValue,
  'ARG CARGO_LLVM_COV_VERSION=' + nextCoverage), 'only the existing coverage declaration may change');
const coveragePolicy = (await ownership(coverageSource, coverageFile)).filter(row => row.depName === 'cargo-llvm-cov');
assert.equal(coveragePolicy.length, 1);
ordinaryPolicy(coveragePolicy[0]);
assert.equal(coveragePolicy[0].groupName, null, 'the existing coverage ARG has no inherited group');
const heldTools = (await ownership(coverageSource, coverageFile)).filter(row =>
  ['cargo-deny', 'cargo-semver-checks', 'zizmor', 'docker.io/library/node', 'mcr.microsoft.com/devcontainers/rust'].includes(row.depName));
assert.equal(heldTools.length, 5);
assert.ok(heldTools.every(row => !row.enabled), 'other image/tool holds must remain');
const featurePolicy = await applyPackageRules({ ...config, manager: 'devcontainer', datasource: 'docker',
  packageName: 'ghcr.io/devcontainers/features/github-cli', packageFile: '.devcontainer/devcontainer.json', updateType: 'patch' });
assert.equal(featurePolicy.enabled, false, 'Feature proposal hold remains');
const obsoleteCoverage = '# renovate: datasource=crate depName=cargo-llvm-cov' + NL +
  '        run: cargo install --locked --version 1.2.3 cargo-llvm-cov' + NL;
assert.equal((await ownership(obsoleteCoverage, fileName)).filter(row => row.depName === 'cargo-llvm-cov').length, 0,
  'retired workflow install owner must remain absent');
const withoutCoverageException = { ...config, packageRules: config.packageRules.filter(rule =>
  !(rule.enabled === true && rule.matchPackageNames?.includes('cargo-llvm-cov'))) };
const disabledCoverage = (await ownership(coverageSource, coverageFile, withoutCoverageException)).find(row => row.depName === 'cargo-llvm-cov');
assert.throws(() => ordinaryPolicy(disabledCoverage), /ordinary update must remain enabled/);
assert.equal(disabledCoverage.groupName, coveragePolicy[0].groupName, 'the narrow exception must not alter grouping');
const unnormalizedCoverage = await applyPackageRules({ ...config, ...coverageDependency, manager: 'regex', packageFile: coverageFile, updateType: 'patch' });
assert.equal(unnormalizedCoverage.enabled, false, 'raw extraction lacks production normalization and cannot prove the exception');
const coverageOwnership = { normalization: { module: 'dist/' + normalizerModule, sha256: normalizerSha256, unnormalizedEnabled: unnormalizedCoverage.enabled }, ownerCount: coverageOwners.length, exactReplacement: true,
  policy: coveragePolicy, heldTools, featureHeld: featurePolicy.enabled === false, obsoleteInstallOwners: 0 };
// Remove only this rule when unattended writer adoption is verified, then restore
// the inherited automerge expectation for the actual source slots.
const { description: holdDescription, ...automationHold } = local.packageRules.at(-1);
assert.ok(holdDescription);
assert.deepEqual(automationHold, {
  matchManagers: ['github-actions', 'custom.regex'],
  matchDatasources: ['github-digest'],
  matchPackageNames: ['Strukturpiloten/boxferry'],
  matchCurrentValue: '/^automation-v1$/',
  automerge: false,
}, 'the final local rule must hold only the automation-v1 digest for both owners');
const withoutAutomationHold = { ...config, packageRules: config.packageRules.slice(0, -1) };
// Every source revision occurrence retains its existing native/custom owner.
const sourceRevision = JSON.parse(fs.readFileSync(path.join(source, '.github/automation.json'), 'utf8')).revision;
const sourcePinOwners = [];
for (const file of ['.github/automation.json', '.github/renovate.json',
  ...fs.readdirSync(path.join(source, '.github/workflows')).filter(name => /\.ya?ml$/.test(name)).map(name => '.github/workflows/' + name)]) {
  const contents = fs.readFileSync(path.join(source, file), 'utf8');
  const count = contents.split(sourceRevision).length - 1;
  if (!count) continue;
  const rows = (await ownership(contents, file, config, 'digest')).filter(row => row.depName === 'Strukturpiloten/boxferry');
  const inheritedRows = (await ownership(contents, file, withoutAutomationHold, 'digest')).filter(row => row.depName === 'Strukturpiloten/boxferry');
  assert.equal(rows.length, count, 'each immutable automation occurrence needs one owner in ' + file);
  assert.equal(inheritedRows.length, count, file);
  for (const [index, row] of rows.entries()) {
    assert.equal(row.datasource, 'github-digest', file);
    assert.equal(row.currentValue, 'automation-v1', file);
    assert.equal(row.currentDigest, sourceRevision, file);
    assert.equal(row.enabled, true, file);
    assert.equal(row.groupName, 'Shared BoxFerry automation', file);
    assert.equal(row.minimumReleaseAge, '0 days', file);
    assert.equal(inheritedRows[index].automerge, true, file);
    assert.deepEqual(row, { ...inheritedRows[index], automerge: false }, file);
    assert.equal(row.approval, false, file);
  }
  sourcePinOwners.push({ file, declaredOccurrences: count, rows, inheritedRows });
}
assert.deepEqual([...new Set(sourcePinOwners.flatMap(({ rows }) => rows.map(row => row.manager)))].sort(),
  ['github-actions', 'regex']);
const policyCases = [];
for (const [label, dependency, expectedAge, fixed] of [
  ['ordinary Rust', { manager: 'cargo', datasource: 'crate', packageName: 'serde', packageFile: 'Cargo.toml' }, '3 days', false],
  ['exact first-party release', { manager: 'cargo', datasource: 'crate', packageName: 'podman-lens', packageFile: 'Cargo.toml' }, '0 days', false],
  ['similarly named third-party crate', { manager: 'cargo', datasource: 'crate', packageName: 'podman-lens-extra', packageFile: 'Cargo.toml' }, '3 days', false],
  ['fixed provider bootstrap', { manager: 'custom.regex', datasource: 'pypi', packageName: 'PyYAML', packageFile: 'conformance/provider-config-matrix.toml' }, '3 days', true],
  ['ordinary development Python', { manager: 'pep621', datasource: 'pypi', packageName: 'ruff', packageFile: 'pyproject.toml' }, '3 days', false],
  ['different BoxFerry ref', { manager: 'github-actions', datasource: 'github-digest', packageName: 'Strukturpiloten/boxferry', packageFile: fileName, currentValue: 'main', updateType: 'digest' }, '0 days', false],
]) {
  const effective = await applyPackageRules({ ...config, updateType: 'patch', ...dependency });
  assert.equal(effective.minimumReleaseAge, expectedAge, label);
  assert.equal(effective.dependencyDashboardApproval, false, label);
  assert.equal(effective.enabled === false, fixed, label);
  if (!fixed) assert.equal(effective.automerge, true, label);
  policyCases.push({ label, dependency, enabled: effective.enabled !== false, automerge: effective.automerge, approval: effective.dependencyDashboardApproval, minimumReleaseAge: effective.minimumReleaseAge });
}
const report = { runtime: version, selectedRuntimeImage: pin, nativeRows, customRows, active, ownerControls, coverageOwnership, sourcePinOwners, policyCases, yamlGrouping, scope: 'real frozen native/custom extraction and effective rules; Node inactivity, unique literal runner owners, disabled qualified provider Python/matrix routes, preserved Action SHA and ordinary Python updates; no registry lookup, updates, engine operations or repository writes' };
fs.writeFileSync(output, JSON.stringify(report, null, 2) + NL);
console.log(JSON.stringify({ nativeNodeRows: nativeRows.length, customNodeRows: customRows.length, activeNodeLookups: active.length }));

"""
    with tempfile.TemporaryDirectory(prefix="compose-native-node-") as temporary:
        output = Path(temporary) / "native-owner.json"
        result = subprocess.run(
            [
                node,
                "--input-type=module",
                "-e",
                script,
                str(runtime.resolve()),
                str(ROOT),
                str(selected),
                str(output),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
            env={**os.environ, "LOG_LEVEL": "fatal"},
        )
        if result.returncode:
            raise ValueError(
                "native extraction/effective-policy contract failed: "
                + result.stdout
                + result.stderr
            )
        report: dict[str, object] = json.loads(output.read_text())
        return report


if __name__ == "__main__":
    if len(sys.argv) in (2, 3) and sys.argv[1] == "--native-renovate-contract":
        provided = (
            sys.argv[2] if len(sys.argv) == 3 else os.environ.get("BOXFERRY_RENOVATE_PACKAGE")
        )
        if not provided:
            raise SystemExit(
                "--native-renovate-contract requires BOXFERRY_RENOVATE_PACKAGE or an explicit verified-cache path; no runtime is acquired"
            )
        cached = Path(provided)
        print(json.dumps(verify_cached_native_node_owner(cached), indent=2))
    else:
        unittest.main()
