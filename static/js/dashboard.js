/* Dashboard view */
(function () {
  const { api, on, toast, escapeHtml, statusPillClass, humanStatus, renderLogRow, loadOverview } = window.IGPanel;
  const tasksMap = new Map();
  let logs = [];

  function renderAccount(account) {
    const el = document.getElementById("dashAccount");
    const sub = document.getElementById("dashAccountStatus");
    if (el) el.textContent = account ? `@${account.username}` : "None";
    if (sub) sub.textContent = account ? humanStatus(account.status) : "Connect an account to begin";
  }

  function renderStats(stats) {
    if (!stats) return;
    document.getElementById("dashRunning").textContent = stats.running_tasks ?? 0;
    document.getElementById("dashSent").textContent = stats.total_sent ?? 0;
    document.getElementById("dashFailed").textContent = stats.failed_tasks ?? 0;
    document.getElementById("dashErrorsSub").textContent = `${stats.total_errors ?? 0} delivery error(s)`;
  }

  function renderTasks() {
    const tbody = document.getElementById("dashTasksBody");
    const items = Array.from(tasksMap.values());
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">No tasks started yet.</td></tr>';
      return;
    }
    tbody.innerHTML = items
      .map((t) => {
        const pillCls = statusPillClass(t.status);
        const btn = t.is_active
          ? `<button class="btn btn-danger btn-sm" data-stop-task="${escapeHtml(t.task_id)}">Stop</button>`
          : `<span class="muted">—</span>`;
        return `
          <tr>
            <td>
              <strong>${escapeHtml(t.thread_title)}</strong>
              <div class="mono muted">${escapeHtml(t.thread_id)}</div>
            </td>
            <td>${escapeHtml(t.mode)}</td>
            <td>${t.sent_count} / ${t.max_messages === 0 ? "∞" : t.max_messages}</td>
            <td><span class="pill ${pillCls}">${escapeHtml(humanStatus(t.status))}</span></td>
            <td>${btn}</td>
          </tr>`;
      })
      .join("");

    tbody.querySelectorAll("[data-stop-task]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const taskId = btn.getAttribute("data-stop-task");
        btn.disabled = true;
        try {
          await api(`/api/tasks/${encodeURIComponent(taskId)}/stop`, { method: "POST" });
          toast("Stopping task…", "warning");
        } catch (err) {
          toast(err.message, "error");
          btn.disabled = false;
        }
      });
    });
  }

  function renderLogs() {
    const feed = document.getElementById("dashLogFeed");
    if (!logs.length) {
      feed.innerHTML = '<div class="empty-cell">Waiting for live events…</div>';
      return;
    }
    feed.innerHTML = logs.slice(-60).map(renderLogRow).join("");
    feed.scrollTop = feed.scrollHeight;
  }

  on("connected", (payload) => {
    renderAccount(payload.active_account);
    renderStats(payload.stats);
    tasksMap.clear();
    (payload.tasks || []).forEach((t) => tasksMap.set(t.task_id, t));
    renderTasks();
    if (payload.recent_logs) {
      logs = payload.recent_logs;
      renderLogs();
    }
  });

  on("accounts_update", (payload) => renderAccount(payload.active_account));
  on("stats_update", (stats) => renderStats(stats));
  on("task_update", (task) => {
    tasksMap.set(task.task_id, task);
    renderTasks();
  });
  on("log_entry", (entry) => {
    logs.push(entry);
    if (logs.length > 100) logs.shift();
    renderLogs();
  });
  on("logs_cleared", () => {
    logs = [];
    renderLogs();
  });

  document.addEventListener("DOMContentLoaded", async () => {
    const data = await loadOverview();
    if (!data) return;
    renderAccount(data.active_account);
    renderStats(data.stats);
    (data.tasks || []).forEach((t) => tasksMap.set(t.task_id, t));
    renderTasks();
    logs = data.recent_logs || [];
    renderLogs();
  });
})();
