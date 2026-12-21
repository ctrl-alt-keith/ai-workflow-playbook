"""Behavioral coverage of artifact targets through both shipped wrappers."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from launcher_support import ROOT, current_commit, load_launcher
import test_claude_review_launcher as claude_tests
import test_codex_review_launcher as codex_tests


class StandaloneReviewLauncherTests(unittest.TestCase):
    def test_artifact_boundary_regenerates_on_content_collision(self):
        load_launcher(ROOT / "scripts/claude-review", "artifact_boundary")
        shared = sys.modules["review_launcher"]
        candidate = {"path": "/proposal.md", "byte_length": 8, "sha256": "a" * 64}
        request = {"sha256": "b" * 64}
        with mock.patch.object(shared.secrets, "token_hex", side_effect=["deadbeef", "cafebabe"]):
            prompt, boundary = shared.artifact_review_prompt(
                b"Review the proposal", candidate, b"deadbeef", request)
        self.assertEqual(boundary, "cafebabe")
        self.assertEqual(prompt.count(b"cafebabe"), 2)

    def run_case(self, provider, root, *args, prompt=b""):
        if provider == "claude":
            binary = claude_tests.ClaudeReviewLauncherTests().make_fake_claude(
                root, f"pwd > {root / 'provider-cwd'}\nprintf '%s\\n' \"$@\" > {root / 'provider-args'}\ncat\n")
            command = [str(ROOT / "scripts/claude-review"), "--claude-bin", str(binary)]
        else:
            binary = codex_tests.CodexReviewLauncherTests().make_fake_codex(
                root, f"pwd > {root / 'provider-cwd'}\nprintf '%s\\n' \"$@\" > {root / 'provider-args'}\n"
                      'cat > "$out"\n')
            command = [str(ROOT / "scripts/codex-review"), "--codex-bin", str(binary)]
        command.extend(args)
        if provider == "codex":
            command.extend(codex_tests.TERRA)
        return subprocess.run(command, cwd=root, input=prompt, capture_output=True, check=False)

    def test_standalone_artifact_is_primary_candidate_without_git(self):
        for provider in ("claude", "codex"):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                content = b"Architecture proposal CAK-344\n"
                artifact = root / "proposal.md"
                artifact.write_bytes(content)
                digest = hashlib.sha256(content).hexdigest()
                request = root / "request.txt"
                request.write_bytes(b"Review this proposal.\n")
                request_digest = hashlib.sha256(request.read_bytes()).hexdigest()
                diagnostics = root / "diagnostics.json"
                output = root / "review.txt"
                result = self.run_case(provider, root, "--candidate-artifact", str(artifact),
                                       "--candidate-sha256", digest, "--diagnostics-file", str(diagnostics),
                                       "--review-request-file", str(request),
                                       "--review-request-sha256", request_digest,
                                       "--review-output-file", str(output))
                self.assertEqual(result.returncode, 0, result.stderr.decode())
                record = json.loads(diagnostics.read_text())
                self.assertEqual(record["candidate"], {"kind": "immutable_artifact", "path": str(artifact),
                                                       "byte_length": len(content), "sha256": digest})
                self.assertEqual(record["target_kind"], "immutable_artifact")
                provider_cwd = Path((root / "provider-cwd").read_text().strip()).resolve()
                self.assertNotEqual(provider_cwd, root.resolve())
                self.assertEqual(Path(record["execution_directory"]).resolve(), provider_cwd)
                if provider == "codex":
                    self.assertFalse(record["configured_envelope"]["git_repo_check"])
                    self.assertIn("--skip-git-repo-check", (root / "provider-args").read_text())
                self.assertEqual(record["review_request"], {"path": str(request),
                                                            "byte_length": len(request.read_bytes()),
                                                            "sha256": request_digest})
                self.assertIn(content, output.read_bytes())
                self.assertIn(record["prompt_boundary"].encode(), output.read_bytes())
                self.assertEqual(output.read_bytes().count(record["prompt_boundary"].encode()), 2)
                self.assertIn(b"Review question:\nReview this proposal.", output.read_bytes())
                self.assertNotIn(b"HEAD commit at launch", output.read_bytes())
                if provider == "claude":
                    envelope = record["configured_envelope"]
                    self.assertEqual(envelope["tools"], [])
                    self.assertEqual(envelope["disallowed_tools"], ["*"])
                    self.assertEqual(envelope["mcp_config"], {"mcpServers": {}})
                    self.assertFalse(envelope["network_access"]["granted"])
                    argv = (root / "provider-args").read_text().splitlines()
                    self.assertEqual(argv[argv.index("--tools") + 1], "")
                    self.assertEqual(argv[argv.index("--disallowedTools") + 1], "*")
                    self.assertNotIn("--add-dir", argv)
                    load_launcher(ROOT / "scripts/claude-review", "artifact_readback")
                    shared = sys.modules["review_launcher"]
                    with self.assertRaisesRegex(ValueError, "review request"):
                        shared.verify_diagnostics_readback(
                            diagnostics, provider="claude", attempt_kind="review", process_exit=0,
                            candidate=record["candidate"], selection={"model": None, "effort": None})
                    shared.verify_diagnostics_readback(
                        diagnostics, provider="claude", attempt_kind="review", process_exit=0,
                        candidate=record["candidate"], selection={"model": None, "effort": None},
                        review_request=record["review_request"])
                    with self.assertRaisesRegex(ValueError, "review request"):
                        shared.verify_diagnostics_readback(
                            diagnostics, provider="claude", attempt_kind="review", process_exit=0,
                            candidate=record["candidate"], selection={"model": None, "effort": None},
                            review_request={**record["review_request"], "sha256": "0" * 64})

    def test_validation_is_provider_free_and_rejects_unsafe_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact, request = root / "candidate.md", root / "request.txt"
            content = b"Synthetic proposal\n"
            artifact.write_bytes(content)
            request.write_bytes(content)
            digest = hashlib.sha256(content).hexdigest()
            marker = root / "provider-called"
            binary = root / "claude"
            binary.write_text(f"#!/bin/sh\ntouch {marker}\nexit 99\n")
            binary.chmod(0o700)
            command = [str(ROOT / "scripts/claude-review"), "--validate-artifact",
                       "--claude-bin", str(binary), "--candidate-artifact", str(artifact),
                       "--candidate-sha256", digest, "--review-request-file", str(request),
                       "--review-request-sha256", digest]
            result = subprocess.run(command, input=b"", capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            record = json.loads(result.stderr.decode().removeprefix("claude-review diagnostics: "))
            self.assertEqual(record["attempt_kind"], "artifact_validation")
            self.assertEqual(record["candidate"]["sha256"], digest)
            self.assertEqual(record["review_request"]["sha256"], digest)
            self.assertEqual(record["configured_envelope"]["tools"], [])
            self.assertNotIn("claude_version", record)
            codex_command = [str(ROOT / "scripts/codex-review"), "--validate-artifact",
                             "--codex-bin", str(binary), *command[4:], *codex_tests.TERRA]
            result = subprocess.run(codex_command, input=b"", capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            codex_record = json.loads(result.stderr.decode().removeprefix("codex-review diagnostics: "))
            self.assertFalse(codex_record["configured_envelope"]["git_repo_check"])
            self.assertNotIn("codex_version", codex_record)
            for path in (artifact, request):
                for case in ("empty", "large", "invalid_utf8", "symlink", "fifo", "directory", "mismatch"):
                    with self.subTest(path=path.name, case=case):
                        path.unlink()
                        if case == "symlink":
                            path.symlink_to(binary)
                        elif case == "fifo":
                            os.mkfifo(path)
                        elif case == "directory":
                            path.mkdir()
                        else:
                            path.write_bytes({"empty": b"", "large": b"x" * 1000001,
                                              "invalid_utf8": b"\xff", "mismatch": b"different"}[case])
                        arguments = list(command)
                        if case == "invalid_utf8":
                            flag = "--candidate-sha256" if path == artifact else "--review-request-sha256"
                            arguments[arguments.index(flag) + 1] = hashlib.sha256(b"\xff").hexdigest()
                        result = subprocess.run(arguments, input=b"", capture_output=True, timeout=10)
                        self.assertEqual(result.returncode, 70)
                        expected = {"empty": b"must not be empty", "large": b"exceeds 1000000 bytes",
                                    "invalid_utf8": b"must be UTF-8 text", "symlink": path.name.encode(),
                                    "fifo": b"must be a regular file", "directory": b"must be a regular file",
                                    "mismatch": b"SHA-256 mismatch"}[case]
                        self.assertIn(expected, result.stderr)
                        path.rmdir() if path.is_dir() else path.unlink()
                        path.write_bytes(content)
            for extra, stdin in [(["--auth-preflight"], b""), (["--health-probe"], b""),
                                 (["--candidate-commit", current_commit()], b""),
                                 (["--review-output-file", str(root / "output")], b""),
                                 (["--", "--tools", "Read"], b""), ([], b"extra request")]:
                result = subprocess.run([*command, *extra], input=stdin, capture_output=True)
                self.assertEqual(result.returncode, 70, result.stderr.decode())
            self.assertFalse(marker.exists())

    def test_missing_conflicting_and_mismatched_target_fail(self):
        for provider in ("claude", "codex"):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                artifact = root / "proposal.md"
                artifact.write_text("review me")
                digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
                request = root / "request.txt"
                request.write_text("Review the artifact")
                request_digest = hashlib.sha256(request.read_bytes()).hexdigest()
                request_args = ("--review-request-file", str(request),
                                "--review-request-sha256", request_digest)
                cases = [
                    ((), b"review target"),
                    (("--candidate-artifact", str(artifact)), b"--candidate-sha256"),
                    (("--candidate-sha256", digest), b"--candidate-artifact"),
                    (("--candidate-artifact", str(artifact), "--candidate-sha256", "0" * 64,
                      *request_args), b"mismatch"),
                    (("--candidate-artifact", str(artifact), "--candidate-sha256", digest,
                      *request_args, "--candidate-commit", current_commit()), b"mutually exclusive"),
                    (("--candidate-artifact", str(artifact), "--candidate-sha256", digest),
                     b"--review-request-file"),
                    (("--candidate-artifact", str(artifact), "--candidate-sha256", digest,
                      "--review-request-file", str(request)), b"--review-request-sha256"),
                    (("--candidate-artifact", str(artifact), "--candidate-sha256", digest,
                      "--review-request-file", str(request), "--review-request-sha256", "0" * 64),
                     b"review request SHA-256 mismatch"),
                    (("--candidate-artifact", str(artifact), "--candidate-artifact", str(artifact),
                      "--candidate-sha256", digest, *request_args), b"may be provided only once"),
                ]
                for arguments, message in cases:
                    with self.subTest(arguments=arguments):
                        result = self.run_case(provider, root, *arguments)
                        self.assertEqual(result.returncode, 70)
                        self.assertIn(message, result.stderr)
                with self.subTest(arguments="nonempty stdin"):
                    result = self.run_case(provider, root, "--candidate-artifact", str(artifact),
                                           "--candidate-sha256", digest, *request_args,
                                           prompt=b"unbound conversational request")
                    self.assertEqual(result.returncode, 70)
                    self.assertIn(b"standard input must be empty", result.stderr)

    def test_repository_mismatch_still_fails(self):
        for provider in ("claude", "codex"):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                result = self.run_case(provider, root, "--candidate-commit", current_commit(),
                                       prompt=b"Review repository candidate.\n")
                self.assertEqual(result.returncode, 70)
                self.assertIn(b"not a readable Git worktree", result.stderr)
