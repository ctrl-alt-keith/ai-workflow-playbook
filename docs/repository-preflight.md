# Repository Preflight

## Purpose

`scripts/repository-preflight` is a small read-only check for workstation and
repository prerequisites before repository automation or worker fan-out begins.

It verifies:

- GitHub SSH authentication succeeds with `ssh -T` against the configured
  GitHub SSH target (default: `git@github.com`)
- The configured SSH target and repository URL use the same host
- `gh` is installed and authenticated
- the playbook repository is reachable through `git ls-remote`

When available, `ssh-add -l` is used only for diagnostic context. It is not a
readiness gate because some agent-backed flows, including 1Password SSH agent,
can authenticate to GitHub without listing identities through `ssh-add -l`.
The authoritative SSH readiness check is actual GitHub SSH authentication via
`ssh -T` against the effective SSH target. Before that check, the script
rejects a repository URL and SSH target that name different hosts.

The script does not install tools, mutate Git state, change credentials, push,
commit, or update SSH configuration. SSH checks use batch mode and strict host
key checking so a missing `known_hosts` entry fails instead of being added by
the preflight.

Passing repository preflight establishes repository and workstation
prerequisites. It does not establish executor availability, model
qualification, or provider authentication. Executor and provider checks stay
with their respective adapters and launchers.

For isolated HTTPS Git read, use
`scripts/repository-preflight --https-git-read https://github.com/OWNER/REPO.git`.
This profile requires Git and Python 3 on `PATH`.
The `.git` suffix is optional; both forms are normalized to a `.git` URL for
Git, removing and re-adding exactly one optional suffix. Each path segment
accepts ASCII letters, digits, `.`, `_`, and `-`, except `.` or `..`; userinfo,
query, fragment, and extra path are rejected. This profile runs a 30-second noninteractive
`git ls-remote HEAD` without task Git credentials or inherited Git configuration.
It forwards `PATH` and only set HTTP(S) proxy, `NO_PROXY`, `SSL_CERT_FILE`,
`SSL_CERT_DIR`, `GIT_SSL_CAINFO`, and `GIT_SSL_CAPATH` variables. Success proves
anonymous or proxy-routed read for that URL only; credentialed Git access,
push, GitHub API, and reviewer access require separate checks. No arguments
retain the SSH and `gh` profile.

For a repository expected to have no refs yet, use the explicit
`--https-git-read-empty` profile with the same exact HTTPS URL. It uses the
same isolated transport and URL checks, but queries all refs without requiring
`HEAD`: only a successful Git response with zero advertised refs passes.
Transport or authentication failure and any advertised ref fail separately.
The strict `--https-git-read` profile still requires an advertised `HEAD`.
An empty-profile pass establishes read access and absence of advertised refs
at that moment, not push capability or permission to create the first ref.

## Usage

Before repository automation or worker fan-out, run the shared preflight from
the Playbook checkout:

```text
Before starting repository work, run:

cd /ABSOLUTE/PATH/TO/ai-workflow-playbook
./scripts/repository-preflight

If it exits non-zero, stop and report the failing check and remediation.
```

This catches common stale Monday-morning failures, such as broken GitHub SSH
authentication or an expired GitHub CLI session, while the task is still cheap
to restart.

## Overrides

Use overrides only when checking a different GitHub repository or GitHub SSH
endpoint with the same read-only pattern:

- `REPOSITORY_PREFLIGHT_REPO_URL`: repository URL used for the final
  `git ls-remote` reachability check.
- `REPOSITORY_PREFLIGHT_GITHUB_SSH_TARGET`: SSH target used for the direct
  `ssh -T` GitHub authentication check (default: `git@github.com`).

Keep both overrides pointed at the same GitHub account or host context. The
preflight fails before authentication if their hosts differ. If they describe
different environments, the preflight must not be allowed to pass one
credential surface while failing or misrepresenting the other.
