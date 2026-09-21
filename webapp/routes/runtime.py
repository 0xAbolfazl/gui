"""API routes for the Ollama tab, backed by ``MSHCore.ollama.runtime``.

Covers get_status, install, start and stop. Each mutating route answers with the
resulting status so the browser renders observed state rather than an assumed
outcome.
"""

import os

from flask import Blueprint

from MSHCore.ollama import runtime as ollama_runtime

from ..responses import body, describe_error, fail, ok, read_timeout

blueprint = Blueprint("runtime", __name__, url_prefix="/api/ollama")

# The official installer is a shell script that writes into /usr/local, so it is
# run with sudo from a terminal. Windows has no equivalent one-liner: its
# installer is a desktop application, which the install route runs from a
# downloaded file.
LINUX_INSTALL_COMMAND = "curl -fsSL https://ollama.com/install.sh | sh"


def _platform() -> str:
    """Return the platform key the installer flows are chosen by.

    Returns:
        str: ``windows`` for ``nt``, otherwise ``linux``.
    """
    return "windows" if os.name == "nt" else "linux"


def _installation(status: dict | None = None) -> dict:
    """Describe how Ollama is installed on this platform.

    Args:
        status: Core status dict to extend. A fresh one is read when omitted.

    Returns:
        dict: The status dict with 'platform' and, off Windows,
        'install_command' added.
    """
    status = ollama_runtime.get_status() if status is None else status
    status["platform"] = _platform()

    if status["platform"] == "linux":
        status["install_command"] = LINUX_INSTALL_COMMAND

    return status


@blueprint.route("/status")
def api_ollama_status():
    """Return whether Ollama is installed, running, and at which version."""
    try:
        return ok(_installation())
    except Exception as error:
        return fail(describe_error(error))


@blueprint.route("/start", methods=["POST"])
def api_ollama_start():
    """Start the Ollama server and wait for its API to answer."""
    try:
        timeout = read_timeout(body(), ollama_runtime.START_TIMEOUT)
    except (TypeError, ValueError):
        return fail("Timeout must be a number", 400)

    try:
        ollama_runtime.start(timeout)
    except RuntimeError as error:
        return fail(str(error), 502)
    except Exception as error:
        return fail(describe_error(error))

    return ok(_installation())


@blueprint.route("/stop", methods=["POST"])
def api_ollama_stop():
    """Terminate the Ollama server and wait for its API to go quiet."""
    try:
        timeout = read_timeout(body(), ollama_runtime.STOP_TIMEOUT)
    except (TypeError, ValueError):
        return fail("Timeout must be a number", 400)

    try:
        ollama_runtime.stop(timeout)
    except RuntimeError as error:
        return fail(str(error), 502)
    except Exception as error:
        return fail(describe_error(error))

    status = _installation()

    # core stops the server process, but the Ollama desktop/tray app supervises
    # it and starts a fresh one immediately. Report that instead of claiming a
    # stop that did not stick.
    return ok(status, restarted=status["running"])


@blueprint.route("/install", methods=["POST"])
def api_ollama_install():
    """Run an Ollama installer already present on this machine.

    Only Windows takes an installer file: Ollama's Linux install is a sudo
    command the user runs in a terminal, and Linux has no Ollama desktop app to
    prepare one.
    """
    if _platform() != "windows":
        return fail(
            "Ollama is installed on Linux with "
            f"'{LINUX_INSTALL_COMMAND}' from a terminal, so there is no "
            "installer to run here.",
            400,
        )

    installer = (body().get("installer_path") or "").strip()

    if not installer:
        return fail("A path to the Ollama installer is required", 400)

    try:
        ollama_runtime.install(installer)
    except FileNotFoundError as error:
        return fail(str(error), 400)
    except Exception as error:
        return fail(describe_error(error))

    return ok(_installation())
