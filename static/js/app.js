/* Shared frontend helpers, WebSocket client, and navigation */
window.IGPanel = (function () {
  const listeners = {};
  let socket = null;
  let lastOverview = null;

  function on(event, handler) {
    if (!listeners[event]) listeners[event] = [];
    listeners[event].push(handler);
  }

  function emitLocal(event, payload) {
    (listeners[event] || []).forEach((fn) => {
      try {
        fn(payload);
      } catch (err) {
        console.error("Listener error for", event, err);
      }
    });
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatTime(iso) {
    if (!iso) return "—";
    try {
      const d = new Date(iso);
      return d.toLocaleTimeString([], { hour12: false });
    } catch {
      return iso;
    }
  }

  function statusPillClass(status) {
    const s = String(status || "").toLowerCase();
    if (["connected", "running", "completed", "success"].includes(s)) return "pill-success";
    if (["stopping", "starting", "warning", "challenge_required"].includes(s)) return "pill-warn";
    if (["failed", "expired", "suspended", "restricted", "error"].includes(s)) return "pill-danger";
    return "pill-muted";
  }

  function humanStatus(status) {
    return String(status || "idle").replace(/_/g, " ").replace(/\b\w/g, (m) => m.toUpperCase());
  }

  function toast(message, type = "info") {
    const container = document.getElementById("toastContainer");
    if (!container) return;
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, 4200);
  }

  function showAlert(el, message, type = "error") {
    if (!el) return;
    el.className = `alert alert-${type}`;
    el.textContent = message;
    el.classList.remove("hidden");
  }

  function hideAlert(el) {
    if (!el) return;
    el.classList.add("hidden");
  }

  async function api(path, options = {}) {
    const opts = {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    };
    const resp = await fetch(path, opts);
    let data = {};
    try {
      data = await resp.json();
    } catch {
      data = { ok: false, error: `Server returned HTTP ${resp.status}.` };
    }
    if (!resp.ok || data.ok === false) {
      const err = new Error(data.error || `Request failed (${resp.status}).`);
      err.status = resp.status;
      err.code = data.code;
      err.data = data;
      throw err;
    }
    return data;
  }

  function renderLogRow(entry) {
    const level = escapeHtml(entry.level || "INFO");
    const cat = escapeHtml(entry.category || "app");
    const msg = escapeHtml(entry.message || "");
    const time = escapeHtml(formatTime(entry.created_at));
    return `
      <div class="log-row ${level}">
        <span class="log-time">${time}</span>
        <span class="log-lvl ${level}">${level}</span>
        <span class="log-cat">${cat}</span>
        <span class="log-msg">${msg}</span>
      </div>`;
  }

  function updateWsBadge(connected, label) {
    const pill = document.getElementById("wsStatusPill");
    const text = document.getElementById("wsStatusText");
    if (!pill || !text) return;
    pill.className = `pill ${connected ? "pill-success" : "pill-warn"}`;
    text.textContent = label || (connected ? "Live" : "Reconnecting…");
  }

  function updateHeaderAccount(account) {
    const side = document.getElementById("sidebarAccountName");
    const badge = document.getElementById("headerAccountBadge");
    const label = account ? `@${account.username}` : "No Account";
    if (side) side.textContent = account ? label : "None connected";
    if (badge) {
      badge.textContent = label;
      badge.className = `pill ${account && account.status === "connected" ? "pill-success" : "pill-muted"}`;
    }
  }

  function initSocket() {
    if (typeof window.io !== "function") {
      updateWsBadge(false, "HTTP Mode");
      return;
    }
    socket = window.io({
      transports: ["websocket", "polling"],
      reconnection: true,
      reconnectionDelay: 1500,
    });

    socket.on("connect", () => {
      updateWsBadge(true, "WebSocket Live");
      emitLocal("ws_status", true);
    });

    socket.on("disconnect", () => {
      updateWsBadge(false, "Disconnected");
      emitLocal("ws_status", false);
    });

    socket.on("connect_error", () => {
      updateWsBadge(false, "Reconnecting…");
      emitLocal("ws_status", false);
    });

    socket.on("connected", (payload) => {
      updateHeaderAccount(payload.active_account);
      emitLocal("connected", payload);
    });

    socket.on("state_sync", (payload) => {
      updateHeaderAccount(payload.active_account);
      emitLocal("state_sync", payload);
    });

    socket.on("log_entry", (entry) => emitLocal("log_entry", entry));
    socket.on("logs_cleared", () => emitLocal("logs_cleared"));
    socket.on("task_update", (task) => emitLocal("task_update", task));
    socket.on("stats_update", (stats) => emitLocal("stats_update", stats));
    socket.on("accounts_update", (payload) => {
      updateHeaderAccount(payload.active_account);
      emitLocal("accounts_update", payload);
    });
  }

  async function loadOverview() {
    try {
      const data = await api("/api/overview");
      lastOverview = data;
      updateHeaderAccount(data.active_account);
      return data;
    } catch (err) {
      toast(err.message, "error");
      return null;
    }
  }

  function initShellControls() {
    const menuBtn = document.getElementById("menuBtn");
    const sidebar = document.getElementById("sidebar");
    const backdrop = document.getElementById("sidebarBackdrop");
    const toggleNav = (open) => {
      if (!sidebar || !backdrop) return;
      sidebar.classList.toggle("open", open);
      backdrop.classList.toggle("open", open);
    };
    if (menuBtn) menuBtn.addEventListener("click", () => toggleNav(!sidebar.classList.contains("open")));
    if (backdrop) backdrop.addEventListener("click", () => toggleNav(false));

    const stopAllBtn = document.getElementById("globalStopAllBtn");
    if (stopAllBtn) {
      stopAllBtn.addEventListener("click", async () => {
        stopAllBtn.disabled = true;
        try {
          const res = await api("/api/tasks/stop-all", { method: "POST" });
          toast(`Stop signal sent (${res.stopped_count} active task(s)).`, "warning");
        } catch (err) {
          toast(err.message, "error");
        } finally {
          stopAllBtn.disabled = false;
        }
      });
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    initShellControls();
    initSocket();
  });

  function attachLiveConsole(feedEl, clearBtnEl, initialLogs = []) {
    if (!feedEl) return;
    let items = Array.isArray(initialLogs) ? initialLogs.slice(-100) : [];

    function render() {
      if (!items.length) {
        feedEl.innerHTML = '<div class="empty-cell">Waiting for live events…</div>';
        return;
      }
      feedEl.innerHTML = items.map(renderLogRow).join("");
      feedEl.scrollTop = feedEl.scrollHeight;
    }

    on("connected", (payload) => {
      if (payload && Array.isArray(payload.recent_logs)) {
        items = payload.recent_logs.slice(-100);
        render();
      }
    });
    on("log_entry", (entry) => {
      items.push(entry);
      if (items.length > 150) items.shift();
      render();
    });
    on("logs_cleared", () => {
      items = [];
      render();
    });

    if (clearBtnEl) {
      clearBtnEl.addEventListener("click", async () => {
        try {
          await api("/api/logs", { method: "DELETE" });
          toast("Logs cleared.", "info");
        } catch (err) {
          toast(err.message, "error");
        }
      });
    }

    render();
    return {
      setLogs(nextLogs) {
        items = Array.isArray(nextLogs) ? nextLogs.slice(-100) : [];
        render();
      },
    };
  }

  return {
    on,
    api,
    toast,
    showAlert,
    hideAlert,
    escapeHtml,
    formatTime,
    statusPillClass,
    humanStatus,
    renderLogRow,
    attachLiveConsole,
    updateHeaderAccount,
    loadOverview,
    getLastOverview: () => lastOverview,
  };
})();
