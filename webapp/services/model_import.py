"""Background execution of model imports.

``MSHCore.ollama.model.add_model`` runs 'ollama create' against a local
weights file, which for a large model can take minutes — the same kind of
work the benchmark services drive from a worker thread, so an import runs the
same way and its state stays readable and cancellable while it works.

Only one import runs at a time: two 'ollama create' processes would race for
the same model name and Ollama's layer cache, so a second request is refused
rather than queued.

The add endpoint keeps its blocking contract — the page's add form awaits the
final answer — so the route starts the job and waits for it to settle before
responding. The wait is what makes the form unchanged; the job underneath is
what makes the wait observable: a reload mid-import no longer orphans the
import, and the status and cancel endpoints reach it from anywhere.
"""

from datetime import datetime
import threading
import time
import uuid

from MSHCore.cancellation import CancellationToken, OperationCancelled
from MSHCore.ollama import model as ollama_model

from ..responses import describe_error

_lock = threading.Lock()
_job: dict | None = None

ACTIVE_STATUS = "running"

# How long a caller waits for the import's own thread to settle. An import has
# no timeout of its own — a multi-gigabyte copy takes as long as it takes — so
# None waits indefinitely and only the caller decides otherwise.
WAIT_TIMEOUT: float | None = None


def _snapshot(job: dict) -> dict:
    """Build the API-facing view of an import job.

    Elapsed time is derived on read rather than stored, so a running import
    reports a live duration without the worker having to tick anything. There
    is deliberately no percentage: the import reports no intermediate
    readings, and inventing one would say more than the job knows.

    Args:
        job: Internal job record.

    Returns:
        dict: Job state safe to serialise.
    """
    if job["status"] == ACTIVE_STATUS:
        elapsed = time.monotonic() - job["started_monotonic"]
    else:
        elapsed = job["elapsed_seconds"]

    return {
        "id": job["id"],
        "status": job["status"],
        "model": job["model"],
        "path": job["path"],
        "elapsed_seconds": elapsed,
        "started_at": job["started_at"],
        "finished_at": job["finished_at"],
        "error": job["error"],
        "result": job["result"],
        # The HTTP status the failure maps to, mirroring what a blocking core
        # call would have answered: 400 for bad input, 500 for the rest. None
        # unless the import failed.
        "error_status": job["error_status"],
    }


def _record_outcome(job: dict, outcome: dict) -> None:
    """Settle a finished import and record its final timings.

    Args:
        job: The running job the import belongs to.
        outcome: Status, error, result and the failure status code, as
            classified from the core call by the worker.
    """
    with _lock:
        job.update(outcome)
        job["elapsed_seconds"] = time.monotonic() - job["started_monotonic"]
        job["finished_at"] = datetime.now().strftime("%H:%M:%S")


def _work(job: dict) -> None:
    """Run one import to completion and record its outcome.

    The failure status code mirrors what a blocking core call would have
    answered: a bad name, path or file is the caller's mistake (400) and an
    Ollama-side failure is the server's (500).

    Args:
        job: Internal job record to fill in.
    """
    try:
        output = ollama_model.add_model(
            model_name=job["model"],
            model_path=job["path"],
            cancellation=job["token"],
        )
    except OperationCancelled:
        # MSHCore kills the 'ollama create' process, so nothing registers
        # under the model's name and nothing needs cleaning up here.
        outcome = {
            "status": "cancelled",
            "error": None,
            "result": None,
            "error_status": None,
        }
    except (ValueError, TypeError, FileNotFoundError) as error:
        outcome = {
            "status": "failed",
            "error": f"{type(error).__name__}: {error}",
            "result": None,
            "error_status": 400,
        }
    except Exception as error:
        outcome = {
            "status": "failed",
            "error": describe_error(error),
            "result": None,
            "error_status": 500,
        }
    else:
        outcome = {
            "status": "done",
            "error": None,
            "result": output,
            "error_status": None,
        }

    _record_outcome(job, outcome)

    with _lock:
        job["done"].set()


def start(model_name: str, model_path: str) -> dict:
    """Begin a model import in the background, replacing any finished one.

    Args:
        model_name: Name to register the model under in Ollama.
        model_path: Local filesystem path to the weights file.

    Returns:
        dict: Snapshot of the newly started job.

    Raises:
        RuntimeError: If an import is already running.
    """
    global _job

    with _lock:
        if _job is not None and _job["status"] == ACTIVE_STATUS:
            raise RuntimeError(
                "A model import is already running. Wait for it to finish "
                "before starting another."
            )

        _job = {
            "id": uuid.uuid4().hex[:12],
            "status": ACTIVE_STATUS,
            "model": model_name,
            "path": model_path,
            "started_monotonic": time.monotonic(),
            "started_at": datetime.now().strftime("%H:%M:%S"),
            "finished_at": None,
            "elapsed_seconds": 0.0,
            "error": None,
            "result": None,
            "error_status": None,
            "token": CancellationToken(),
            # Set once the worker records the outcome; wait() sleeps on it.
            "done": threading.Event(),
        }

        job = _job

    # Daemon, so an import in flight never keeps the dev server alive.
    threading.Thread(
        target=_work,
        args=(job,),
        name=f"model-import-{job['id']}",
        daemon=True,
    ).start()

    with _lock:
        return _snapshot(job)


def status() -> dict | None:
    """Return the current import job snapshot.

    Returns:
        dict | None: Snapshot, or None when no import has been started.
    """
    with _lock:
        return _snapshot(_job) if _job is not None else None


def wait(timeout: float | None = WAIT_TIMEOUT) -> dict | None:
    """Block until the current import settles and return its final snapshot.

    Args:
        timeout: Seconds to wait at most, or None to wait as long as the
            import takes.

    Returns:
        dict | None: The final snapshot, or the running one when the timeout
            ran out first.
    """
    with _lock:
        job = _job

    if job is None:
        return None

    job["done"].wait(timeout)

    return status()


def cancel() -> bool:
    """Request cancellation of the running import.

    MSHCore stops at the next safe point — it kills the 'ollama create'
    process, and Ollama discards the partial import — so nothing registers
    under the model's name. The job then settles into the ``cancelled``
    status the status endpoint reports.

    Returns:
        bool: Whether a running import was found to cancel.
    """
    with _lock:
        if _job is None or _job["status"] != ACTIVE_STATUS:
            return False

        _job["token"].cancel("cancelled from the dashboard")
        return True
