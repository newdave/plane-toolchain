# Support

This project has a single maintainer. Help is best effort, with no guaranteed response time.

## Where to go

| You have | Go to |
| --- | --- |
| A question about setup or use | The [documentation](README.md#documentation) first, then open an issue with the "Feature request or question" form |
| A bug in this toolchain | Open an issue with the bug report form |
| An idea or request | Open an issue with the "Feature request or question" form |
| A vulnerability | [SECURITY.md](SECURITY.md). Do not open a public issue |
| A problem with Plane Cloud or its hosted MCP server | Plane's own support. This project cannot fix the service |

## Before you open an issue

- In a project that uses Plane, run `bash .plane/plane.sh status` and `bash .plane/plane.sh doctor`, and include what they print. In a checkout of this repository, run `mise run plane:status` and `mise run check`.
- Give the release or commit you use.
- Remove API keys, workspace and project identifiers, private endpoints and task contents. Use placeholder values.
