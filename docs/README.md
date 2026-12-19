# Plane Toolchain documentation

Every chapter is listed below, grouped by who needs it. The [front page](../README.md) has the quickstart and the headline benchmark figures.

Each fact has one home. A chapter explains what it owns and links to the others for the rest.

## Part I: Introduction

For anyone deciding whether to use the toolchain.

| Chapter | What it covers |
| --- | --- |
| [Overview](../README.md) | What the toolchain is, the quickstart and the measured effect. |
| [Architecture](architecture.md) | The hosted MCP server, the local facade, the CLI, the launcher and the clients, and how a request flows between them. |
| [Technology stack](technology-stack.md) | Languages, dependencies and the tools used to build, check and release. |

## Part II: Using it

For project owners who install the integration and the people who work with it.

| Chapter | What it covers |
| --- | --- |
| [Project installation](project-install.md) | Prerequisites, installing from a release archive, checking with `doctor`, upgrading, reverting and uninstalling. |
| [Configuration](configuration.md) | `config/local.env`, the API key from the environment or sops, the enable switch, the owner's switch and client registration. |
| [Usage](usage.md) | Walkthroughs of a task lifecycle, Pages, comments, relations and Intake, from the CLI and from an agent. |
| [Agent workflow](agent-workflow.md) | The installed skill, the `AGENTS.md` block and the lifecycle conventions agents follow. |
| [GitHub Actions](github-actions.md) | The pull request gate and the evidence events. |
| [Troubleshooting](troubleshooting.md) | Common failures by symptom, with the message, the cause and the fix. |

## Part III: How the facade works

For agent authors and anyone who wants to know what happens to a call.

| Chapter | What it covers |
| --- | --- |
| [Upstream tool coverage](tool-coverage.md) | Which hosted actions have a verb, which still need `raw`, and the hosted contract check. |
| [Request translation and verification](request-translation.md) | Name resolution, Markdown conversion, sparse fields, write verification and request pacing. |
| [Combined verbs](combined-verbs.md) | The verbs that fold several hosted requests into one call, and what they report when a step fails. |
| [Safety model](safety-model.md) | The `destructive` flag, the owner's switch, protected states and labels, credentials and the endpoint allow-list. |
| [Plane data model](data-model.md) | The Plane objects and fields the toolchain reads and writes, and the Markdown conversion rules. |

## Part IV: Evidence and reference

For contributors and readers who want the evidence.

| Chapter | What it covers |
| --- | --- |
| [Benchmarks](benchmarks.md) | Every published figure with its date and revision, and how to reproduce a run. |
| [The measure command](measure.md) | The options and scenarios of the benchmark command, and how to read its report. |
| [Benchmark method](benchmark-method.md) | How the read and write benchmarks measure, in enough detail to repeat them. |
| [CLI evaluation](cli-evaluation.md) | The evaluation behind the decision to ship a CLI. |
| [Reference](reference.md) | Entry points, launcher modes, installer commands, exit codes and environment variables. |
| [Plane CLI](cli.md) | Every CLI command and its options. |
| [Facade reference](facade.md) | The eight MCP tools, their actions and examples. |
| [Design decisions](decisions/README.md) | The index of decision records. |
| [Contributing](../CONTRIBUTING.md) | Local setup, checks, landing a branch and releasing. |

## Where other material lives

Planning narratives, designs and implementation plans are kept in Plane Pages, not in this repository. Released changes are in the [changelog](../CHANGELOG.md). Report a vulnerability through the [security policy](../SECURITY.md).
