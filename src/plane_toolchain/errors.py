"""The errors that every verb shares, with the text a caller sees."""

from plane_toolchain.connection import cause_of
from plane_toolchain.ids import canonical
from plane_toolchain.write_outcome import Outcome, ReadbackError


class UsageError(Exception):
    """Invalid arguments; exit code 2."""


class PartialWriteError(ReadbackError):
    """A valid task identity is available after an incomplete create workflow."""

    def __init__(self, task_id: str, failed=None, pending=(), cause=None):
        self.task_id = canonical(task_id)
        detail = ""
        if failed:
            detail = f" Outcome unknown for {', '.join(failed)}."
        if pending:
            detail += f" Not attempted: {', '.join(pending)}."
        if cause is not None:
            detail += f" Cause: {cause_of(cause)}."
        super().__init__(
            f"Task created with id {self.task_id}; verification or follow-up failed.{detail}"
            " Inspect it before retrying"
        )


class PartialUpdateError(ReadbackError):
    """A combined task update stopped part way; the message names each change by option only."""

    def __init__(self, applied, failed=None, outcome=None, pending=(), unconfirmed=(), cause=None):
        parts = ["applied " + (", ".join(applied) or "nothing")]
        if failed:
            how = "refused, not applied" if outcome == Outcome.REFUSED else "outcome unknown"
            parts.append(f"{', '.join(failed)} {how}")
        if pending:
            parts.append("not attempted " + ", ".join(pending))
        if outcome == "unreadable":
            parts.append("the readback failed, so nothing is confirmed")
        if unconfirmed:
            parts.append("not confirmed by readback " + ", ".join(unconfirmed))
        if cause is not None:
            parts.append(f"cause: {cause_of(cause)}")
        super().__init__(
            "Task update incomplete: " + "; ".join(parts) + ". Inspect the task before retrying"
        )
