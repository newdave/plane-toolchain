"""Entry point for the GitHub PR gate and delivery evidence actions.

Thin layer over ``plane_toolchain.github_evidence``: a GitHub REST client, the
Plane preflight, error classification, annotations and the job summary. Every
failure prints a fixed, secret-free cause; no URL, header or body is echoed.
"""

import asyncio
import contextlib
import json
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlsplit

import httpx2
from plane_toolchain import github_evidence as ge
from plane_toolchain.connection import (
    AccessError,
    PageWriteError,
    RateLimited,
    StatusError,
    TRANSPORT_FAILURES,
    ToolError,
    TransportError,
    connection,
    own_words,
)


class Failure(Exception):
    """A failure whose message is fixed, secret-free text."""


def _require_sha(sha: str, message: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise Failure(message)


class GitHub:
    """Minimal GitHub REST reads and the one status write the gate needs."""

    def __init__(
        self,
        token: str,
        repository: str,
        api_url: str = "https://api.github.com",
        client: httpx2.Client | None = None,
    ) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
            raise ValueError("Invalid repository")
        self._token = token
        self._repository = repository
        self._api_url = api_url.rstrip("/")
        self._client = client or httpx2.Client(timeout=30)

    def _request(self, operation: str, method: str, path: str, **options):
        headers = {
            "Authorization": "Bearer " + self._token,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        url = f"{self._api_url}/repos/{self._repository}{path}"
        try:
            response = self._client.request(method, url, headers=headers, **options)
        except httpx2.HTTPError:
            raise Failure(f"GitHub {operation} failed (network error)") from None
        except Exception:
            raise Failure(f"GitHub {operation} failed (request error)") from None
        if not 200 <= response.status_code < 300:
            raise Failure(f"GitHub {operation} failed (HTTP {response.status_code})")
        try:
            return response.json()
        except ValueError:
            raise Failure(f"GitHub {operation} failed (invalid response)") from None

    def pull(self, number: int) -> dict:
        return self._request("pull", "GET", f"/pulls/{int(number)}")

    def commit(self, sha: str) -> dict:
        _require_sha(sha, "Invalid commit SHA")
        return self._request("commit", "GET", f"/commits/{sha}")

    def compare(self, base: str, head: str) -> list[dict]:
        """Commits a push added; the compare endpoint caps a range at 250 commits."""
        _require_sha(base, "Invalid commit SHA")
        _require_sha(head, "Invalid commit SHA")
        commits: list[dict] = []
        for page in range(1, 4):
            data = self._request(
                "compare",
                "GET",
                f"/compare/{base}...{head}",
                params={"per_page": 100, "page": page},
            )
            commits.extend(data["commits"])
            if len(commits) >= data["total_commits"]:
                return commits
        raise Failure("Commit listing incomplete")

    def pulls_for_commit(self, sha: str) -> list[dict]:
        _require_sha(sha, "Invalid commit SHA")
        pulls: list[dict] = []
        for page in range(1, 31):
            rows = self._request(
                "commit pulls",
                "GET",
                f"/commits/{sha}/pulls",
                params={"per_page": 100, "page": page},
            )
            pulls.extend(rows)
            if len(rows) < 100:
                return pulls
        raise Failure("Commit PR listing incomplete")

    def files(self, number: int) -> list[str]:
        names: list[str] = []
        for page in range(1, 31):
            rows = self._request(
                "files",
                "GET",
                f"/pulls/{int(number)}/files",
                params={"per_page": 100, "page": page},
            )
            names.extend(row["filename"] for row in rows)
            if len(rows) < 100:
                return names
        raise Failure("PR file listing incomplete")

    def post_status(self, sha: str, state: str, description: str) -> None:
        _require_sha(sha, "Invalid PR SHA")
        self._request(
            "status",
            "POST",
            f"/statuses/{sha}",
            json={"state": state, "context": "Plane task references", "description": description},
        )


@dataclass(frozen=True)
class Inputs:
    """Parsed, validated environment contract."""

    key: str = field(repr=False)
    token: str = field(repr=False)
    project: str
    comment_source: str
    refs: ge.ReferenceRules
    maintenance: ge.MaintenanceRules
    repository: str
    event_name: str
    event_path: str
    ref: str
    sha: str
    api_url: str
    server_url: str
    label: str = ""
    conclusion: str = ""
    run_id: int = 0
    attempt: int = 0


def _integer(env: Mapping[str, str], name: str, default: int) -> int:
    text = env.get(name, "").strip() or str(default)
    try:
        return int(text)
    except ValueError:
        raise ValueError(f"{name} must be an integer") from None


def _conclusion(env: Mapping[str, str]) -> str:
    direct = env.get("PLANE_EVIDENCE_CONCLUSION", "").strip()
    needs = env.get("PLANE_EVIDENCE_NEEDS", "").strip()
    if direct and needs:
        raise ValueError("Set only one of PLANE_EVIDENCE_CONCLUSION and PLANE_EVIDENCE_NEEDS")
    if direct:
        if direct not in {"success", "failure", "cancelled"}:
            raise ValueError("PLANE_EVIDENCE_CONCLUSION must be success, failure or cancelled")
        return direct
    if not needs:
        raise ValueError("Set PLANE_EVIDENCE_CONCLUSION or PLANE_EVIDENCE_NEEDS")
    try:
        data = json.loads(needs)
        results = {name: value["result"] for name, value in data.items()}
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("PLANE_EVIDENCE_NEEDS must be the JSON of needs") from None
    if not results:
        raise ValueError("PLANE_EVIDENCE_NEEDS is empty")
    return ge.aggregate(results)


def _api_url(env: Mapping[str, str]) -> str:
    """Return GITHUB_API_URL once it is safe to send the GitHub token there.

    It must be https without user information, query or fragment, and its host must be
    api.github.com or the host named by PLANE_GITHUB_ENTERPRISE_HOST.
    """
    url = env.get("GITHUB_API_URL", "") or "https://api.github.com"
    allowed = {"api.github.com"}
    enterprise = env.get("PLANE_GITHUB_ENTERPRISE_HOST", "").strip().lower()
    if enterprise:
        allowed.add(enterprise)
    problem = ValueError(
        "GITHUB_API_URL must be https on api.github.com or PLANE_GITHUB_ENTERPRISE_HOST, "
        "without user information, query or fragment"
    )
    if re.search(r"[\s\\]", url):
        raise problem
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        raise problem from None
    netloc = host if port is None else f"{host}:{port}"
    if (
        parts.scheme != "https"
        or "@" in parts.netloc
        or parts.query
        or parts.fragment
        or "?" in url
        or "#" in url
        or netloc not in allowed
    ):
        raise problem
    return url


def inputs(env: Mapping[str, str], mode: Literal["gate", "evidence", "commits"]) -> Inputs:
    """Validate the contract the actions set from their inputs."""
    minimum = _integer(env, "PLANE_REFERENCES_MIN", 1)
    maximum = _integer(env, "PLANE_REFERENCES_MAX", 3)
    if minimum < 1 or maximum < 1 or minimum > maximum:
        raise ValueError("PLANE_REFERENCES_MIN and PLANE_REFERENCES_MAX need 1 <= min <= max")
    pattern = env.get("PLANE_REFERENCES_PATTERN", "") or ge.ReferenceRules.pattern
    try:
        re.compile(pattern)
    except re.error:
        raise ValueError("PLANE_REFERENCES_PATTERN is not a valid regular expression") from None
    sources = {}
    for name in ("PLANE_COMMENT_SOURCE",):
        sources[name] = env.get(name, "").strip()
        if not sources[name]:
            raise ValueError(f"{name} must not be empty")
    refs = ge.ReferenceRules(
        field=env.get("PLANE_REFERENCES_FIELD", "") or ge.ReferenceRules.field,
        pattern=pattern,
        minimum=minimum,
        maximum=maximum,
    )
    files = tuple(
        line.strip()
        for line in env.get("PLANE_MAINTENANCE_ALLOWED_FILES", "").splitlines()
        if line.strip()
    )
    maintenance = ge.MaintenanceRules(
        field=env.get("PLANE_MAINTENANCE_FIELD", ""),
        value=env.get("PLANE_MAINTENANCE_VALUE", "") or ge.MaintenanceRules.value,
        author=env.get("PLANE_MAINTENANCE_AUTHOR", ""),
        title_prefix=env.get("PLANE_MAINTENANCE_TITLE_PREFIX", ""),
        branch_prefix=env.get("PLANE_MAINTENANCE_BRANCH_PREFIX", ""),
        base=env.get("PLANE_MAINTENANCE_BASE", ""),
        allowed_files=files,
    )
    extra = {}
    if mode == "evidence":
        label = env.get("PLANE_EVIDENCE_LABEL", "").strip()
        if not label:
            raise ValueError("PLANE_EVIDENCE_LABEL must not be empty")
        extra = {
            "label": label,
            "conclusion": _conclusion(env),
            "run_id": _integer(env, "GITHUB_RUN_ID", 0),
            "attempt": _integer(env, "GITHUB_RUN_ATTEMPT", 1),
        }
    _register(env.get("PLANE_API_KEY", ""), env.get("GH_TOKEN", ""))
    return Inputs(
        key=env.get("PLANE_API_KEY", ""),
        token=env.get("GH_TOKEN", ""),
        project=env.get("PLANE_PROJECT", ""),
        comment_source=sources["PLANE_COMMENT_SOURCE"],
        refs=refs,
        maintenance=maintenance,
        repository=env.get("GITHUB_REPOSITORY", ""),
        event_name=env.get("GITHUB_EVENT_NAME", ""),
        event_path=env.get("GITHUB_EVENT_PATH", ""),
        ref=env.get("GITHUB_REF", ""),
        sha=env.get("GITHUB_SHA", ""),
        api_url=_api_url(env),
        server_url=env.get("GITHUB_SERVER_URL", "") or "https://github.com",
        **extra,
    )


def _leaf(error: BaseException) -> BaseException:
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    # The connection wraps a lost request; the retry rules need the failure behind it.
    if isinstance(error, TransportError) and error.__cause__ is not None:
        return error.__cause__
    return error


def _status(error: BaseException) -> int | None:
    """HTTP status carried by an error, from its response or its text."""
    error = _leaf(error)
    if _is_connection_error(error):
        return None  # its text may carry an address or port, never a status
    # Recorded by connection.decode (hosted tool result) or by the endpoint response hook.
    if isinstance(error, (StatusError, AccessError, PageWriteError)):
        return error.status
    answered = getattr(error, "http_status", None)
    if isinstance(answered, int):
        return answered
    code = getattr(getattr(error, "response", None), "status_code", None)
    if isinstance(code, int) and 400 <= code <= 599:
        return code
    if isinstance(error, TRANSPORT_FAILURES):
        return None  # the server or a library wrote its text, so it decides nothing
    found = re.search(r"(?<!\d)([45]\d\d)(?!\d)", own_words(str(error)))
    return int(found[1]) if found else None


def _retry_after(error: BaseException) -> float | None:
    error = _leaf(error)
    if isinstance(error, RateLimited) and error.retry_after is not None:
        return float(error.retry_after)
    value = getattr(getattr(error, "response", None), "headers", {}).get("Retry-After")
    if value is None and not isinstance(error, TRANSPORT_FAILURES):
        found = re.search(r"retry-after\W+(\d+(?:\.\d+)?)", own_words(str(error)), re.I)
        value = found[1] if found else None
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def _is_connection_error(error: BaseException) -> bool:
    """A connection-level failure: no HTTP status, so nothing reached the server."""
    return isinstance(_leaf(error), (httpx2.ConnectError, httpx2.ConnectTimeout))


def retrying(call, *, sleep=asyncio.sleep, attempts: int = 3):
    """Wrap an MCP call: reads (list, retrieve) retry 429, 5xx and connection errors.

    Creates run once, since a failed write may or may not have landed.

    Waits are 2, 4 and 8 s, or Retry-After when present, capped at 30 s. Failures
    carry the tool and action so ``classify`` can name them.
    """

    async def wrapped(name, arguments):
        action = arguments.get("action", "")
        retries = 0
        while True:
            try:
                return await call(name, arguments)
            except Exception as error:
                with contextlib.suppress(AttributeError):
                    _leaf(error).plane_operation = f"{name.replace('_', ' ')} {action}".strip()
                code = _status(error)
                transient = (
                    code == 429 or (code is not None and code >= 500) or _is_connection_error(error)
                )
                if action not in {"list", "retrieve"} or not transient or retries >= attempts:
                    raise
                wait = _retry_after(error)
                await sleep(min(wait if wait is not None else 2 * 2**retries, 30.0))
                retries += 1

    return wrapped


async def preflight(call, project: str) -> dict:
    """Name a 401, 403 or empty project before resolution starts, and return the project."""

    async def step(what: str, name: str, arguments: dict):
        try:
            return await call(name, arguments)
        except Exception as error:
            code = _status(error)
            detail = (
                f" (HTTP {code})"
                if code
                else " (connection error)"
                if _is_connection_error(error)
                else ""
            )
            raise Failure(f"Plane bot cannot {what}{detail}") from None

    found = await step("read the project", "project", {"action": "retrieve", "project_id": project})
    data = await step(
        "list tasks",
        "workitem",
        {"action": "list", "project_id": project, "per_page": 1},
    )
    rows = data if isinstance(data, list) else (data or {}).get("results", [])
    if not rows:
        raise Failure("Plane bot sees no tasks in the project")
    await step(
        "list comments",
        "workitem_comment",
        {"action": "list", "project_id": project, "workitem_id": rows[0]["id"], "per_page": 1},
    )
    return found if isinstance(found, dict) else {}


_SECRETS: set[str] = set()


def _register(*values: str) -> None:
    _SECRETS.update(value for value in values if value)


def classify(error: BaseException) -> str:
    """Fixed, secret-free cause text; never a URL, header or response body.

    This output reaches CI logs and job summaries, which others can read, so the hosted reason
    a message carries elsewhere is left out here.
    """
    error = _leaf(error)
    if type(error) in {Failure, ValueError, ToolError}:
        text = own_words(str(error))
        if not any(secret in text for secret in _SECRETS):
            return text
        return "Unexpected " + type(error).__name__
    code = _status(error)
    operation = getattr(error, "plane_operation", None)
    if code and operation:
        return f"Plane {operation} failed (HTTP {code})"
    if operation and _is_connection_error(error):
        return f"Plane {operation} failed (connection error)"
    return "Unexpected " + type(error).__name__


GATE_TITLE = "Plane task references"
EVIDENCE_TITLE = "Plane evidence"
COMMITS_TITLE = "Plane commits"
NO_COMMIT = "0" * 40  # the before or after of a push that creates or deletes a branch


def annotate(
    level: Literal["notice", "warning", "error"],
    message: str,
    out=None,
    *,
    title: str = EVIDENCE_TITLE,
) -> None:
    """Write a workflow command; the message is escaped so it cannot inject another."""
    text = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::{level} title={title}::{text}", file=out or sys.stdout, flush=True)


def summarise(line: str, env: Mapping[str, str]) -> None:
    """Append one line to the job summary when the runner provides the file."""
    path = env.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as summary:
            summary.write(line.replace("\r", " ").replace("\n", " ") + "\n")


def _event(config: Inputs) -> dict:
    with open(config.event_path, encoding="utf-8") as handle:
        return json.load(handle)


@contextlib.asynccontextmanager
async def _connected(connect, *, sleep=asyncio.sleep, attempts: int = 3):
    """Open the MCP session, retrying connection errors, naming a failure."""
    async with contextlib.AsyncExitStack() as stack:
        retries = 0
        while True:
            try:
                raw = await stack.enter_async_context(connect())
                break
            except Exception as error:
                if _is_connection_error(error):
                    if retries >= attempts:
                        raise Failure("Plane connection failed (connection error)") from None
                    await sleep(2 * 2**retries)
                    retries += 1
                    continue
                code = _status(error)
                if code is None:
                    raise
                raise Failure(f"Plane connection failed (HTTP {code})") from None
        yield raw


# The only work item keys a reference lookup reads.
GATE_FIELDS = ("id", "sequence_id", "project")


async def _lookup(config: Inputs, call, identity: str) -> dict | None:
    """Fetch one task by its Plane identifier, or None unless it is the project's own task."""
    try:
        found = await call(
            "workitem",
            {
                "action": "retrieve_by_identifier",
                "workitem_identifier": identity,
                "fields": ",".join(GATE_FIELDS),
            },
        )
    except Exception as error:
        if _status(error) == 404:
            return None
        raise
    if not isinstance(found, dict):
        return None
    project = found.get("project")
    project = project.get("id") if isinstance(project, dict) else project
    sequence = found.get("sequence_id")
    # Fail closed: a reply that does not prove project, number and id is a missing task.
    if (
        not isinstance(project, str)
        or project.lower() != config.project.lower()
        or identity.rsplit("-", 1)[1] != str(sequence)
        or isinstance(sequence, bool)
        or not isinstance(found.get("id"), str)
        or not found["id"]
    ):
        return None
    return found


async def _tasks(config: Inputs, call, identities: list[str]) -> dict[str, dict]:
    """Preflight, then find every referenced task; a missing one raises.

    Each distinct reference costs one retrieve by identifier, so the cost follows the number of
    references and not the size of the project.
    """
    project = await preflight(call, config.project)
    identifier = project.get("identifier")
    if not isinstance(identifier, str) or not identifier:
        raise ValueError("Plane project has no identifier")
    tasks: dict[str, dict] = {}
    for identity in dict.fromkeys(identities):
        # A reference with another project's prefix is never looked up.
        if identity.rsplit("-", 1)[0] == identifier:
            found = await _lookup(config, call, identity)
            if found is not None:
                tasks[identity] = found
    for identity in identities:
        if identity not in tasks:
            raise ValueError("Referenced Plane task missing: " + identity)
    return tasks


async def _resolve(config: Inputs, call, selected: list[tuple[ge.Update, list[str]]]):
    """Resolve every reference of every update before anything is written."""
    tasks = await _tasks(config, call, [ref for _, refs in selected for ref in refs])
    return ge.resolved_updates(selected, tasks)


def _changed_files(config: Inputs, github: GitHub, pr: dict) -> list[str]:
    """The PR's changed files, listed only when it asks for the maintenance exemption."""
    asks = ge.needs_files(pr.get("body") or "", config.maintenance)
    return github.files(pr["number"]) if asks else []


async def _publish(config: Inputs, call, resolved) -> int:
    created = 0
    for item, key, content in resolved:
        created += await ge.publish(
            call, config.project, item, key, content, source=config.comment_source
        )
    return created


async def run_gate(
    config: Inputs, github: GitHub, connect, env: Mapping[str, str] | None = None
) -> int:
    """The pull_request_target gate; it fails closed on any error."""
    env = os.environ if env is None else env
    pr = None
    try:
        if config.event_name != "pull_request_target":
            raise Failure("Plane gate runs only on pull_request_target")
        event = _event(config)
        action = event["action"]
        if action not in ge.PR_ACTIONS:
            annotate(
                "notice", f"Plane gate skipped: action {action} is not gated", title=GATE_TITLE
            )
            return 0
        pr = github.pull(int(event["number"]))
        sha = pr["head"]["sha"]
        text = ge.description(pr)
        github.post_status(sha, "pending", text)
        rules = (config.repository, config.refs, config.maintenance)
        ids = ge.gate_references(pr, _changed_files(config, github, pr), *rules)
        if ids:
            if not config.key:
                raise Failure("PLANE_API_KEY unavailable")
            async with _connected(connect) as raw:
                call = retrying(raw)
                tasks = await _tasks(config, call, ids)
                update = ge.gate_comment(event, pr, *rules)
                if update:
                    await _publish(config, call, ge.resolved_updates([(update, ids)], tasks))
        github.post_status(sha, "success", text)
        summarise(f"Plane task references: passed for PR #{pr['number']}", env)
        return 0
    except Exception as error:
        message = classify(error)
        if pr is not None:
            try:
                github.post_status(pr["head"]["sha"], "failure", ge.description(pr))
            except Exception as status_error:
                message += "; " + classify(status_error)
        annotate("error", message, title=GATE_TITLE)
        summarise(f"Plane task references: failed. {message}", env)
        return 1


async def run_evidence(
    config: Inputs, github: GitHub, connect, env: Mapping[str, str] | None = None
) -> int:
    """Record one run's checks on the Plane tasks its PRs name; never the gate."""
    env = os.environ if env is None else env
    if not config.key:
        annotate("notice", "Plane evidence skipped: no PLANE_API_KEY")
        return 0
    try:
        name = config.event_name
        if name == "pull_request":
            head = _event(config)["pull_request"]["head"]
            if (head.get("repo") or {}).get("full_name") != config.repository:
                raise Failure("Plane evidence refuses pull requests from forks")
            sha = head["sha"]
        elif name == "push":
            default = _event(config)["repository"]["default_branch"]
            if config.ref != f"refs/heads/{default}":
                raise Failure("Plane evidence on push runs only for the default branch")
            sha = config.sha
        elif name == "pull_request_target":
            raise Failure("Plane evidence refuses pull_request_target")
        else:
            raise Failure("Plane evidence supports only pull_request and push events")
        prs = ge.matching_prs(github.pulls_for_commit(sha), config.repository, sha)
        wanted = []
        ids_by_number = {}
        for pr in prs:
            files = _changed_files(config, github, pr)
            ids = ge.optional_references(
                pr, files, config.repository, config.refs, config.maintenance
            )
            if ids:
                wanted.append(pr)
                ids_by_number[pr["number"]] = ids
            else:
                annotate("notice", f"Plane evidence skipped PR #{pr['number']}: no task reference")
        if not wanted:
            annotate("notice", "Plane evidence skipped: no pull request names a Plane task")
            return 0
        updates = ge.run_updates(
            wanted,
            config.repository,
            sha,
            label=config.label,
            conclusion=config.conclusion,
            run_id=config.run_id,
            attempt=config.attempt,
            run_url=f"{config.server_url}/{config.repository}/actions/runs/{config.run_id}",
        )
        selected = [(update, ids_by_number[update.source["number"]]) for update in updates]
        async with _connected(connect) as raw:
            call = retrying(raw)
            resolved = await _resolve(config, call, selected)
            created = await _publish(config, call, resolved)
        line = f"{config.label}: recorded {created} of {len(resolved)} Plane comments"
        annotate("notice", line)
        summarise("Plane evidence: " + line, env)
        return 0
    except Exception as error:
        message = classify(error)
        annotate("warning", message)
        summarise(f"Plane evidence: not recorded. {message}", env)
        return 1


async def run_commits(
    config: Inputs, github: GitHub, connect, env: Mapping[str, str] | None = None
) -> int:
    """Record the commits of one default-branch push on the Plane tasks they name."""
    env = os.environ if env is None else env
    if not config.key:
        annotate("notice", "Plane commits skipped: no PLANE_API_KEY", title=COMMITS_TITLE)
        return 0
    try:
        if config.event_name != "push":
            raise Failure("Plane commits supports only push events")
        event = _event(config)
        default = event["repository"]["default_branch"]
        if config.ref != f"refs/heads/{default}":
            raise Failure("Plane commits on push runs only for the default branch")
        before, after = event["before"], event["after"]
        if after == NO_COMMIT:
            annotate("notice", "Plane commits skipped: branch deleted", title=COMMITS_TITLE)
            return 0
        commits = [github.commit(after)] if before == NO_COMMIT else github.compare(before, after)
        selected, problems = ge.commit_references(commits, config.repository, default, config.refs)
        created = resolved = 0
        if selected:
            async with _connected(connect) as raw:
                call = retrying(raw)
                updates = await _resolve(config, call, selected)
                created, resolved = await _publish(config, call, updates), len(updates)
        line = f"checked {len(commits)} commits, recorded {created} of {resolved} Plane comments"
        annotate("notice", line, title=COMMITS_TITLE)
        summarise("Plane commits: " + line, env)
        if problems:
            message = "; ".join(problems)
            annotate("warning", message, title=COMMITS_TITLE)
            summarise(f"Plane commits: skipped commits. {message}", env)
            return 1
        return 0
    except Exception as error:
        message = classify(error)
        annotate("warning", message, title=COMMITS_TITLE)
        summarise(f"Plane commits: not recorded. {message}", env)
        return 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or argv[0] not in {"gate", "evidence", "commits"}:
        print("usage: github_evidence_cli (gate|evidence|commits)", file=sys.stderr)
        return 2
    mode = argv[0]
    if mode in {"evidence", "commits"} and not os.environ.get("PLANE_API_KEY"):
        annotate("notice", f"Plane {mode} skipped: no PLANE_API_KEY")
        return 0
    try:
        config = inputs(os.environ, mode)
        github = GitHub(config.token, config.repository, config.api_url)
    except ValueError as error:
        message = classify(error)
        if mode == "gate":
            annotate("error", message, title=GATE_TITLE)
        else:
            annotate("warning", message)
        summarise(f"Plane {mode}: not run. {message}", os.environ)
        return 1
    run = {"gate": run_gate, "evidence": run_evidence, "commits": run_commits}[mode]
    return asyncio.run(run(config, github, lambda: connection(os.environ)))


if __name__ == "__main__":
    sys.exit(main())
