/* Live WebSocket Logs page */
(function () {
  const { api, on, toast, renderLogRow } = window.IGPanel;
  let allLogs = [];

  function render() {
    const level = document.getElementById("logLevelFilter").value.trim().toUpperCase();
    const query = document.getElementById("logSearchInput").value.trim().toLowerCase();
    const feed = document.getElementById("fullLogFeed");

    const filtered = allLogs.filter((entry) => {
      if (level && entry.level !== level) return false;
      if (query) {
        const hay = `${entry.category} ${entry.message} ${entry.account_username} ${entry.thread_title}`.toLowerCase();
        if (!hay.includes(query)) return false;
      }
      return true;
    });

    if (!filtered.length) {
      feed.innerHTML = '<div class="empty-cell">No log entries match the current filter.</div>';
      return;
    }
    feed.innerHTML = filtered.map(renderLogRow).join("");
    feed.scrollTop = feed.scrollHeight;
  }

  on("log_entry", (entry) => {
    allLogs.push(entry);
    if (allLogs.length > 500) allLogs.shift();
    render();
  });

  on("logs_cleared", () => {
    allLogs = [];
    render();
  });

  document.addEventListener("DOMContentLoaded", async () => {
    try {
      const res = await api("/api/logs?limit=300");
      allLogs = res.logs || [];
      render();
    } catch (err) {
      toast(err.message, "error");
    }

    document.getElementById("logLevelFilter").addEventListener("change", render);
    document.getElementById("logSearchInput").addEventListener("input", render);
    document.getElementById("clearLogsBtn").addEventListener("click", async () => {
      if (!window.confirm("Clear all stored logs?")) return;
      try {
        await api("/api/logs", { method: "DELETE" });
        toast("Logs cleared.", "info");
      } catch (err) {
        toast(err.message, "error");
      }
    });
  });
})();
