// Ollama tab controller: installation state, server status, and process control.

import { runAction } from "../lib/actions.js";
import { api, postJson } from "../lib/api.js";
import {
  escapeHtml,
  fmt,
  hideAlert,
  showAlert,
  skeletons,
  specRows,
  stateValue,
} from "../lib/format.js";
import { t } from "../lib/i18n.js";
import { getOllamaStatus, setOllamaStatus } from "../lib/state.js";
import { setButtonBusy, toast } from "../lib/toast.js";
import { loadModels } from "./models.js";

const ollamaErrorEl = document.getElementById("ollama-error");
const ollamaMetaEl = document.getElementById("ollama-meta");
const refreshStatusBtn = document.getElementById("btn-refresh-status");
const startBtn = document.getElementById("btn-start-ollama");
const stopBtn = document.getElementById("btn-stop-ollama");
const serverStateEl = document.getElementById("server-state");
const serverNoteEl = document.getElementById("server-note");
const installFormEl = document.getElementById("form-install");
const installCommandEl = document.getElementById("install-command");
const installCommandTextEl = document.getElementById("install-command-text");
const copyInstallCommandBtn = document.getElementById("btn-copy-install-command");

/**
 * Show the installation block this platform installs through.
 *
 * Windows runs a downloaded installer file, so it gets the path form. Linux has
 * no installer file — the official install is a sudo command run in a terminal
 * — so it gets that command instead.
 *
 * @param {string} platform "windows" or "linux".
 * @param {string} [command] The Linux install command, when there is one.
 */
function renderInstallation(platform, command) {
  const isWindows = platform === "windows";

  installFormEl.classList.toggle("is-hidden", !isWindows);
  installCommandEl.classList.toggle("is-hidden", isWindows);
  installCommandTextEl.textContent = command || "";
}

/**
 * Paint the status cards, spec table and process control bar.
 *
 * @param {object} data Status dict from core.ollama.runtime.get_status.
 */
function renderStatus(data) {
  document.getElementById("ollama-cards").innerHTML = `
    <div class="card">
      <div class="card-label">${escapeHtml(t("ollama.cardInstalled"))}</div>
      ${stateValue(data.installed, t(data.installed ? "value.yes" : "value.no"))}
      <div class="card-sub">${escapeHtml(
        t(data.installed ? "ollama.cardInstalledYes" : "ollama.cardInstalledNo")
      )}</div>
    </div>
    <div class="card">
      <div class="card-label">${escapeHtml(t("ollama.cardServer"))}</div>
      ${stateValue(data.running, t(data.running ? "value.running" : "value.stopped"))}
      <div class="card-sub">${escapeHtml(t("ollama.cardServerSub"))}</div>
    </div>
    <div class="card">
      <div class="card-label">${escapeHtml(t("ollama.cardVersion"))}</div>
      <div class="card-value" dir="ltr">${escapeHtml(fmt(data.version))}</div>
      <div class="card-sub">${escapeHtml(t("ollama.cardVersionSub"))}</div>
    </div>
  `;

  document.getElementById("ollama-specs").innerHTML = specRows([
    [t("ollama.specInstalled"), t(data.installed ? "value.yes" : "value.no")],
    [t("ollama.specServerRunning"), t(data.running ? "value.yes" : "value.no")],
    [t("ollama.specVersion"), data.version],
  ]);

  if (data.platform) {
    renderInstallation(data.platform, data.install_command);
  }

  if (!data.installed) {
    serverStateEl.className = "control-title is-bad";
    serverStateEl.textContent = t("ollama.notInstalled");
    serverNoteEl.textContent = t("ollama.notInstalledNote");
    startBtn.disabled = true;
    stopBtn.disabled = true;
    return;
  }

  serverStateEl.className = `control-title ${data.running ? "is-good" : "is-bad"}`;
  serverStateEl.textContent = t(data.running ? "ollama.serverUp" : "ollama.serverDown");
  serverNoteEl.textContent = t(
    data.running ? "ollama.serverUpNote" : "ollama.serverDownNote"
  );

  startBtn.disabled = data.running;
  stopBtn.disabled = !data.running;
}

/** Repaint the control bar from the last known status. */
function repaintFromState() {
  const status = getOllamaStatus();

  if (status) {
    renderStatus(status);
  }
}

/**
 * Fetch the runtime status and repaint the tab.
 *
 * @param {{quiet?: boolean}} [options] Skip the loading placeholders.
 */
export async function loadOllamaStatus({ quiet = false } = {}) {
  const restore = setButtonBusy(quiet ? null : refreshStatusBtn);

  if (!quiet) {
    document.getElementById("ollama-cards").innerHTML = skeletons(3);
  }

  try {
    const { data } = await api("/api/ollama/status");
    setOllamaStatus(data);
    hideAlert(ollamaErrorEl);
    renderStatus(data);
    ollamaMetaEl.textContent = t("ollama.checkedAt", {
      time: new Date().toLocaleTimeString(),
    });
  } catch (error) {
    setOllamaStatus(null);
    showAlert(ollamaErrorEl, t("ollama.statusFailed", { error: error.message }));
    document.getElementById("ollama-cards").innerHTML = "";
    document.getElementById("ollama-specs").innerHTML = "";
    ollamaMetaEl.textContent = "";
    startBtn.disabled = false;
    stopBtn.disabled = false;
  } finally {
    restore();
  }
}

function bindStart() {
  startBtn.addEventListener("click", async () => {
    await runAction(
      "runtime.start()",
      t("ollama.starting"),
      () => postJson("/api/ollama/start", {}),
      {
        button: startBtn,
        refresh: false,
        onSuccess: (res) => {
          setOllamaStatus(res.data);
          loadModels({ quiet: true });
          return t("ollama.startedBody", {
            version: res.data.version || t("value.unknown"),
          });
        },
      }
    );

    // Restoring a busy button re-enables it, so paint the real state afterwards.
    repaintFromState();
  });
}

function bindStop() {
  stopBtn.addEventListener("click", async () => {
    // Stopping kills the process, which drops any loaded model, so confirm.
    if (!window.confirm(t("ollama.stopConfirm"))) {
      return;
    }

    await runAction(
      "runtime.stop()",
      t("ollama.stopping"),
      () => postJson("/api/ollama/stop", {}),
      {
        button: stopBtn,
        refresh: false,
        onSuccess: (res) => {
          setOllamaStatus(res.data);
          loadModels({ quiet: true });

          // The Ollama desktop app supervises the server and respawns it, so a
          // successful kill can still leave the API reachable.
          return t(res.restarted ? "ollama.respawned" : "ollama.stoppedBody");
        },
      }
    );

    repaintFromState();
  });
}

function bindInstallForm() {
  installFormEl.addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const path = form.installer_path.value.trim();
    const button = form.querySelector('button[type="submit"]');

    if (!path) {
      toast("error", t("ollama.cannotInstall"), t("ollama.cannotInstallBody"));
      return;
    }

    await runAction(
      "runtime.install()",
      t("ollama.installing"),
      () => postJson("/api/ollama/install", { installer_path: path }),
      {
        button,
        refresh: false,
        onSuccess: (res) => {
          setOllamaStatus(res.data);
          return res.data.installed
            ? t("ollama.installedBody", {
                version: res.data.version || t("value.unknown"),
              })
            : t("ollama.installedNoBinary");
        },
      }
    );

    repaintFromState();
  });
}

/** Copy the install command, selecting it when the clipboard is unavailable. */
function bindCopyInstallCommand() {
  copyInstallCommandBtn.addEventListener("click", async () => {
    const command = installCommandTextEl.textContent.trim();

    if (!command) {
      return;
    }

    try {
      await navigator.clipboard.writeText(command);
      toast("success", t("ollama.commandCopied"), t("ollama.commandCopiedBody"));
    } catch {
      // The clipboard needs a secure context; selecting the text lets the user
      // copy it themselves rather than leaving them with nothing.
      const range = document.createRange();
      range.selectNodeContents(installCommandTextEl);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      toast("error", t("ollama.commandCopyFailed"), t("ollama.commandCopyFailedBody"));
    }
  });
}

/** Bind the Ollama tab controls. */
export function initOllamaPanel() {
  refreshStatusBtn.addEventListener("click", () => loadOllamaStatus());
  bindStart();
  bindStop();
  bindInstallForm();
  bindCopyInstallCommand();
}
