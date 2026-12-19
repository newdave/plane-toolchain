# Security policy

## Supported versions

The latest release and the latest commit on `main` are supported. Security fixes land on `main`
and ship in the next release. Earlier releases receive no fixes.

## Verifying a release
The release workflow signs a build provenance attestation for each release archive after v0.29.0.
[Check the download](docs/project-install.md#check-the-download) gives the command that verifies it.

## Reporting a vulnerability

Please do not open a public issue for a vulnerability.

Report it privately with GitHub private vulnerability reporting: open the **Security** tab and
choose **Report a vulnerability**. This is the same as a security advisory.

Include:

- The affected file or tool, and the commit or version you tested.
- Steps to reproduce, or a proof of concept.
- The impact you expect.

Never include live credentials, API keys, SSH keys or private endpoints in a report. Describe the
problem and use placeholder values instead.

## Scope

In scope:

- The Plane CLI and MCP transport (`src/plane_toolchain/`).
- The project installer and its shim (`scripts/install_project.py`, `templates/project/`).
- The composite GitHub Actions (`.github/actions/`), which receive the Plane API key.
- GitHub Actions examples (`examples/github/`).

Out of scope:

- Plane Cloud and its hosted MCP server. Report those issues to Plane.
- Third-party services and tools that this project calls.

## Response

This project has a single maintainer. I aim to acknowledge reports within a week and to keep you
updated as the fix progresses. Responses are best effort, not a guaranteed service level.

Thanks for helping keep this project and its users safe.
