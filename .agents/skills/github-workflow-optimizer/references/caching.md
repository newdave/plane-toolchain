# Caching

Cache what is slow to fetch and stable between runs: package-manager download stores,
toolchains, browser and tool binaries, and incremental build state. A cache earns its place
only when restoring it is faster than rebuilding what it holds.

## Prefer the setup action's own cache

Most setup actions cache for you with one input. Use it before writing `actions/cache` by
hand: the key, paths and restore order are already right for that ecosystem. Input names
change between major versions, so check the README of the version you pin.

| Ecosystem | Action | Cache setting | Notes |
|---|---|---|---|
| Node npm / yarn / pnpm | `actions/setup-node` | `cache: npm` (or `yarn`, `pnpm`) | pnpm: run `pnpm/action-setup` **before** `setup-node`, or the cache step finds no pnpm. Monorepo: set `cache-dependency-path`. |
| Python pip / poetry / pipenv | `actions/setup-python` | `cache: pip` (or `poetry`, `pipenv`) | Set `cache-dependency-path` when requirements are not at the root. |
| Python uv | `astral-sh/setup-uv` | `enable-cache: true` | Keys on `uv.lock` by default. |
| Go | `actions/setup-go` | caches by default | Keys on `go.sum`; caches modules and the build cache. Set `go-version-file: go.mod`. |
| Rust | `Swatinem/rust-cache` | after the toolchain step | Caches `~/.cargo` registry and git, and `target/` dependencies. |
| Java Maven / sbt | `actions/setup-java` | `cache: maven` (or `sbt`) | |
| Gradle | `gradle/actions/setup-gradle` | built in | Better than `setup-java`'s `cache: gradle`: also caches wrappers and config cache. |
| Ruby | `ruby/setup-ruby` | `bundler-cache: true` | Also runs `bundle install`. |
| .NET | `actions/setup-dotnet` | `cache: true` | Needs `packages.lock.json` (`RestorePackagesWithLockFile`). |
| Docker builds | `docker/build-push-action` | `cache-from: type=gha` / `cache-to: type=gha,mode=max` | Give each image its own `scope=`; needs `docker/setup-buildx-action`. |
| mise / asdf toolchains | `jdx/mise-action` | cache on by default | Caches installed tools keyed on `mise.toml` / `.tool-versions`. |

Pin toolchains from the repo's own pin file (`node-version-file`, `python-version-file`,
`go-version-file`, `rust-toolchain.toml`) so CI and developers use the same version and the
cache key follows it.

## Hand-written caches with `actions/cache`

Use these for downloads no setup action covers:

| What | Path | Key on |
|---|---|---|
| Playwright browsers | `~/.cache/ms-playwright` | Playwright version from the lockfile |
| pre-commit environments | `~/.cache/pre-commit` | `hashFiles('.pre-commit-config.yaml')` plus the Python version |
| Terraform providers | `$TF_PLUGIN_CACHE_DIR` | `hashFiles('**/.terraform.lock.hcl')` |
| Single tool binaries (actionlint, hugo, protoc) | the install dir | the tool version string |
| Compiler caches (ccache, sccache) | their cache dir | branch-independent prefix plus `restore-keys` |

Playwright: a cache hit restores the browsers only. Still run `npx playwright install-deps`
(system packages), or `install --with-deps` only on a miss.

Key shape: `${{ runner.os }}-${{ runner.arch }}-<tool>-<tool version>-${{ hashFiles('<lockfile>') }}`,
with `restore-keys` set to the same prefix without the hash, so a lockfile bump restores the
previous store and downloads only the difference.

## Rules that make caches hit

- **Stable keys.** Leave `github.sha`, `github.run_id`, dates and timestamps out of the
  primary key; a key that changes every run never hits.
- **Cache the store, not the install.** Cache `~/.npm`, the pnpm store, `~/.cache/pip` or
  `~/.cargo/registry`, not `node_modules` or a virtualenv: the store survives runtime and OS
  image updates; the installed tree breaks on them.
- **Save on the default branch.** Caches are scoped to a branch; a pull request can restore
  caches from its own branch and its base branch. Make the workflow run on push to the default
  branch (or on a schedule) so it saves the caches every new branch starts from. A
  workflow that runs only on pull requests starts every new PR cold.
- **One saver per key.** Parallel matrix legs that all try to save the same key race; one wins
  and the rest log a reservation warning. Restore with `actions/cache/restore` in every leg
  and save with `actions/cache/save` in one leg or one job.
- **Size and eviction.** A repository has a cache storage limit (10 GB by default) and
  entries not used for 7 days are evicted. Many large or per-branch keys evict each other and
  everything goes cold. Prefer a few shared keys.
- **Measure.** Compare the restore step's duration with the install it replaces. If restoring
  takes as long as installing (apt packages often do), remove the cache and list it under
  "Left alone" in the report.

## Trust boundary

- A job that runs untrusted code with write access to the cache can poison what trusted jobs
  restore. Jobs on `pull_request_target` or `workflow_run` that check out PR code must not save
  caches that default-branch or release jobs restore.
- Fork pull requests on `pull_request` can restore base-branch caches; what they save is
  scoped to their own merge ref, so they cannot poison the default branch.
- Release and deploy jobs: build from a clean install, or restore only caches the default
  branch saved.
