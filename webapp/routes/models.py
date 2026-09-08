"""API routes for the Models tab, backed by ``MSHCore.ollama.model``.

Maps every model function core exposes:

    GET  /api/ollama/models             list_models
    GET  /api/ollama/models/running     list_running_models
    GET  /api/ollama/models/info        show_model_info
    POST /api/ollama/models/add         add_model, run as a background import
    GET  /api/ollama/models/add/status  poll the running or finished import
    POST /api/ollama/models/add/cancel  ask the running import to stop
    POST /api/ollama/models/remove      remove_model
    POST /api/ollama/models/run         run_model
    POST /api/ollama/models/stop        stop_model
    POST /api/ollama/models/load        load_model
    POST /api/ollama/models/configure   configure_model

The add route keeps its blocking contract — the form awaits the final answer —
but the import underneath runs on a background job (see
``services.model_import``), so the status and cancel endpoints above can
observe and stop an import while it works, including after a page reload.
"""

from flask import Blueprint, request

from MSHCore.ollama import model as ollama_model

from ..parsing import parse_cli_table, parse_model_info
from ..responses import body, call_core, describe_error, fail, ok
from ..services import model_import

blueprint = Blueprint("models", __name__, url_prefix="/api/ollama/models")

DEFAULT_KEEP_ALIVE = "10m"


@blueprint.route("")
def api_models_list():
    """Return the installed models as a table."""
    try:
        return ok(parse_cli_table(ollama_model.list_models()))
    except Exception as error:
        return fail(describe_error(error))


@blueprint.route("/running")
def api_models_running():
    """Return the models currently resident in memory as a table."""
    try:
        return ok(parse_cli_table(ollama_model.list_running_models()))
    except Exception as error:
        return fail(describe_error(error))


@blueprint.route("/info")
def api_model_info():
    """Return metadata sections for one installed model."""
    name = (request.args.get("model") or "").strip()

    if not name:
        return fail("A model name is required", 400)

    try:
        return ok(parse_model_info(ollama_model.show_model_info(name)))
    except RuntimeError as error:
        return fail(str(error), 502)
    except Exception as error:
        return fail(describe_error(error))


@blueprint.route("/add", methods=["POST"])
def api_model_add():
    """Register a local model file with Ollama as a tracked background import.

    The import itself runs on a background job (services.model_import), so it
    stays visible and cancellable through the add/status and add/cancel
    endpoints no matter what the browser does. The route still awaits the
    job's final answer before responding, because the add form reads one
    blocking response — the same envelopes a direct core call would answer.
    """
    payload = body()
    name = (payload.get("model_name") or "").strip()
    path = (payload.get("model_path") or "").strip()

    if not name or not path:
        return fail("Both a model name and a model file path are required", 400)

    try:
        model_import.start(model_name=name, model_path=path)
    except RuntimeError as error:
        # 409: the request is well-formed, an import is just already running.
        return fail(str(error), 409)

    job = model_import.wait()

    if job is None:
        return fail("The import job was lost before it could finish", 500)

    if job["status"] == "done":
        return ok(job["result"])

    if job["status"] == "cancelled":
        return fail("The import was cancelled", 409)

    return fail(job["error"] or "The import failed", job["error_status"] or 500)


@blueprint.route("/add/status")
def api_model_add_status():
    """Return the current import job, or null when none has run."""
    return ok(model_import.status())


@blueprint.route("/add/cancel", methods=["POST"])
def api_model_add_cancel():
    """Ask the running import to stop.

    MSHCore kills the 'ollama create' process, so Ollama discards the partial
    import and nothing registers under the model's name; the job then settles
    into the cancelled status the status endpoint reports.
    """
    if not model_import.cancel():
        return fail("No model import is running", 409)

    return ok(None)


@blueprint.route("/remove", methods=["POST"])
def api_model_remove():
    """Delete a model from local Ollama storage."""
    name = (body().get("model") or "").strip()

    if not name:
        return fail("A model name is required", 400)

    return call_core(ollama_model.remove_model, name)


@blueprint.route("/run", methods=["POST"])
def api_model_run():
    """Run one prompt against a model and return its output."""
    payload = body()
    name = (payload.get("model") or "").strip()
    prompt = payload.get("prompt") or ""

    if not name:
        return fail("A model name is required", 400)

    if not prompt.strip():
        return fail("A prompt is required", 400)

    return call_core(ollama_model.run_model, name, prompt)


@blueprint.route("/stop", methods=["POST"])
def api_model_stop():
    """Unload a running model from memory."""
    name = (body().get("model") or "").strip()

    if not name:
        return fail("A model name is required", 400)

    return call_core(ollama_model.stop_model, name)


@blueprint.route("/load", methods=["POST"])
def api_model_load():
    """Load a model into memory and keep it resident."""
    payload = body()
    name = (payload.get("model") or "").strip()
    keep_alive = (payload.get("keep_alive") or DEFAULT_KEEP_ALIVE).strip()

    if not name:
        return fail("A model name is required", 400)

    try:
        result = ollama_model.load_model(name, keep_alive)
    except (ValueError, TypeError) as error:
        return fail(f"{type(error).__name__}: {error}", 400)
    except Exception as error:
        return fail(describe_error(error))

    # A None return from load_model means the model was already resident.
    if result is None:
        return ok(None, already_loaded=True)

    return ok(result, already_loaded=False)


@blueprint.route("/configure", methods=["POST"])
def api_model_configure():
    """Create a new model from an existing one with different parameters."""
    payload = body()
    source = (payload.get("source_model") or "").strip()
    target = (payload.get("target_model") or "").strip()
    parameters = payload.get("parameters")

    if not source or not target:
        return fail("Both a source and a target model name are required", 400)

    if not isinstance(parameters, dict) or not parameters:
        return fail("At least one configuration parameter is required", 400)

    return call_core(ollama_model.configure_model, source, target, parameters)
