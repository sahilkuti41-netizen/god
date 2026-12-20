/* Multi Group Management page */
(function () {
  const { api, on, toast, showAlert, hideAlert, escapeHtml, statusPillClass, humanStatus, attachLiveConsole } = window.IGPanel;

  let accounts = [];
  let groups = [];
  const selectedIds = new Set();
  const rowConfigs = new Map();
  let minInterval = 30;
  let defaultInterval = 60;
  let maxMessagesCap = 0;
  let defaultMessage = "";

  function renderAccounts() {
    const sel = document.getElementById("mgAccountSelect");
    if (!accounts.length) {
      sel.innerHTML = '<option value="">No accounts</option>';
      return;
    }
    sel.innerHTML = accounts
      .map(
        (a) =>
          `<option value="${a.id}" ${a.is_active ? "selected" : ""}>@${escapeHtml(a.username)}</option>`
      )
      .join("");
  }

  function updateSelectedCount() {
    document.getElementById("mgSelectedCount").textContent = selectedIds.size;
    const allCheckbox = document.getElementById("mgSelectAll");
    allCheckbox.checked = groups.length > 0 && selectedIds.size === groups.length;
  }

  function getRowConfig(group) {
    if (!rowConfigs.has(group.id)) {
      const saved = group.saved_config || {};
      const defaultMax = saved.max_messages !== undefined && saved.max_messages !== null ? Number(saved.max_messages) : 0;
      rowConfigs.set(group.id, {
        message_text: saved.message_text || defaultMessage || "",
        interval_seconds: Math.max(minInterval, saved.interval_seconds || defaultInterval),
        max_messages: maxMessagesCap > 0 && defaultMax > 0 ? Math.min(maxMessagesCap, defaultMax) : defaultMax,
      });
    }
    return rowConfigs.get(group.id);
  }

  function renderTable() {
    const tbody = document.getElementById("mgGroupsBody");
    if (!groups.length) {
      tbody.innerHTML = '<tr><td colspan="8" class="empty-cell">No groups loaded yet. Click <strong>Fetch Groups</strong>.</td></tr>';
      updateSelectedCount();
      return;
    }

    tbody.innerHTML = groups
      .map((g) => {
        const cfg = getRowConfig(g);
        const task = g.task || null;
        const isActive = task && task.is_active;
        const statusText = task ? humanStatus(task.status) : "Idle";
        const pillCls = task ? statusPillClass(task.status) : "pill-muted";
        const errLine =
          task && task.last_error
            ? `<div class="text-danger" style="font-size:11px; margin-top:3px;">${escapeHtml(task.last_error)}</div>`
            : "";

        return `
          <tr data-row-id="${escapeHtml(g.id)}">
            <td>
              <input type="checkbox" class="mg-row-check" data-id="${escapeHtml(g.id)}" ${selectedIds.has(g.id) ? "checked" : ""} />
            </td>
            <td>
              <strong>${escapeHtml(g.name)}</strong>
              <div class="mono muted">${escapeHtml(g.id)} · ${g.member_count} members</div>
              ${errLine}
            </td>
            <td>
              <textarea rows="2" class="mg-msg" data-id="${escapeHtml(g.id)}" maxlength="1000" placeholder="Custom message for this group…">${escapeHtml(cfg.message_text)}</textarea>
            </td>
            <td>
              <input type="number" class="mg-delay" data-id="${escapeHtml(g.id)}" min="${minInterval}" max="86400" value="${cfg.interval_seconds}" />
            </td>
            <td>
              <input type="number" class="mg-max" data-id="${escapeHtml(g.id)}" min="0" ${maxMessagesCap > 0 ? `max="${maxMessagesCap}"` : ""} value="${cfg.max_messages}" title="0 = Unlimited (run until stopped)" />
            </td>
            <td><span class="pill ${pillCls}">${escapeHtml(statusText)}</span></td>
            <td>${task ? `${task.sent_count}/${task.max_messages === 0 ? "∞" : task.max_messages}` : "0"}</td>
            <td>
              <div class="btn-row">
                <button type="button" class="btn btn-primary btn-sm" data-start-id="${escapeHtml(g.id)}" ${isActive ? "disabled" : ""}>Start</button>
                <button type="button" class="btn btn-danger btn-sm" data-stop-id="${escapeHtml(g.id)}" ${!isActive ? "disabled" : ""}>Stop</button>
              </div>
            </td>
          </tr>`;
      })
      .join("");

    tbody.querySelectorAll(".mg-row-check").forEach((cb) => {
      cb.addEventListener("change", () => {
        const id = cb.getAttribute("data-id");
        if (cb.checked) selectedIds.add(id);
        else selectedIds.delete(id);
        updateSelectedCount();
      });
    });

    tbody.querySelectorAll(".mg-msg").forEach((el) => {
      el.addEventListener("input", () => {
        const id = el.getAttribute("data-id");
        const grp = groups.find((g) => g.id === id);
        if (grp) getRowConfig(grp).message_text = el.value;
      });
    });

    tbody.querySelectorAll(".mg-delay").forEach((el) => {
      el.addEventListener("input", () => {
        const id = el.getAttribute("data-id");
        const grp = groups.find((g) => g.id === id);
        if (grp) getRowConfig(grp).interval_seconds = Number(el.value);
      });
    });

    tbody.querySelectorAll(".mg-max").forEach((el) => {
      el.addEventListener("input", () => {
        const id = el.getAttribute("data-id");
        const grp = groups.find((g) => g.id === id);
        if (grp) getRowConfig(grp).max_messages = Number(el.value);
      });
    });

    tbody.querySelectorAll("[data-start-id]").forEach((btn) => {
      btn.addEventListener("click", () => startSingleRow(btn.getAttribute("data-start-id")));
    });

    tbody.querySelectorAll("[data-stop-id]").forEach((btn) => {
      btn.addEventListener("click", () => stopSingleRow(btn.getAttribute("data-stop-id")));
    });

    updateSelectedCount();
  }

  async function startSingleRow(groupId) {
    const alertEl = document.getElementById("mgAlert");
    hideAlert(alertEl);
    const group = groups.find((g) => g.id === groupId);
    if (!group) return;
    const cfg = getRowConfig(group);
    const accountId = Number(document.getElementById("mgAccountSelect").value);

    try {
      const res = await api("/api/tasks/multi/start", {
        method: "POST",
        body: JSON.stringify({
          account_id: accountId,
          tasks: [
            {
              account_id: accountId,
              thread_id: group.id,
              thread_title: group.name,
              message_text: cfg.message_text.trim(),
              interval_seconds: cfg.interval_seconds,
              max_messages: cfg.max_messages,
            },
          ],
        }),
      });
      if (res.started && res.started[0]) {
        group.task = res.started[0];
        toast(`Started task for "${group.name}".`, "success");
      }
      renderTable();
    } catch (err) {
      const detail = err.data && err.data.errors && err.data.errors[0] ? err.data.errors[0].error : err.message;
      showAlert(alertEl, detail, "error");
      toast(detail, "error");
    }
  }

  async function stopSingleRow(groupId) {
    const accountId = document.getElementById("mgAccountSelect").value;
    const taskId = `${accountId}:${groupId}`;
    try {
      const res = await api(`/api/tasks/${encodeURIComponent(taskId)}/stop`, { method: "POST" });
      const grp = groups.find((g) => g.id === groupId);
      if (grp) grp.task = res.task;
      renderTable();
      toast("Stopping group task…", "warning");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function fetchGroups() {
    const alertEl = document.getElementById("mgAlert");
    hideAlert(alertEl);
    const accountId = document.getElementById("mgAccountSelect").value;
    const includeAll = document.getElementById("mgIncludeAll").checked ? "1" : "0";
    if (!accountId) {
      showAlert(alertEl, "Connect an Instagram account on the Accounts page first.", "error");
      return;
    }
    const btn = document.getElementById("mgFetchBtn");
    btn.disabled = true;
    btn.textContent = "Fetching…";
    try {
      const res = await api(`/api/groups?account_id=${encodeURIComponent(accountId)}&include_all=${includeAll}`);
      groups = res.groups || [];
      renderTable();
      toast(`Fetched ${groups.length} conversation(s).`, "success");
    } catch (err) {
      showAlert(alertEl, err.message, "error");
      toast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Fetch Groups";
    }
  }

  on("task_update", (task) => {
    if (task.task_type && task.task_type !== "message") return;
    const grp = groups.find((g) => g.id === task.thread_id);
    if (grp) {
      grp.task = task;
      renderTable();
    }
  });

  document.addEventListener("DOMContentLoaded", async () => {
    const liveConsole = attachLiveConsole(
      document.getElementById("mgLogConsole"),
      document.getElementById("mgClearLogsBtn")
    );

    try {
      const overview = await api("/api/overview");
      accounts = overview.accounts || [];
      minInterval = overview.settings.min_interval_seconds || overview.limits.min_interval_seconds || 30;
      defaultInterval = Math.max(minInterval, overview.settings.default_interval_seconds || 60);
      maxMessagesCap = Number(overview.settings.max_messages_per_task ?? overview.limits.max_messages_per_task ?? 0);
      defaultMessage = overview.settings.default_message || "";

      document.getElementById("mgApplyInterval").min = minInterval;
      document.getElementById("mgApplyInterval").value = defaultInterval;
      if (maxMessagesCap > 0) document.getElementById("mgApplyMax").max = maxMessagesCap;
      document.getElementById("mgApplyMax").value = maxMessagesCap > 0 ? Math.min(10, maxMessagesCap) : 0;
      document.getElementById("mgIncludeAll").checked = Boolean(
        overview.settings.include_all_threads_default
      );
      renderAccounts();
      if (liveConsole) liveConsole.setLogs(overview.recent_logs || []);
    } catch (err) {
      toast(err.message, "error");
    }

    document.getElementById("mgFetchBtn").addEventListener("click", fetchGroups);

    document.getElementById("mgSelectAll").addEventListener("change", (e) => {
      selectedIds.clear();
      if (e.target.checked) groups.forEach((g) => selectedIds.add(g.id));
      renderTable();
    });

    document.getElementById("mgApplyBtn").addEventListener("click", () => {
      if (!selectedIds.size) {
        toast("Select one or more groups first.", "warning");
        return;
      }
      const msg = document.getElementById("mgApplyMsg").value;
      const delay = Number(document.getElementById("mgApplyInterval").value);
      const max = Number(document.getElementById("mgApplyMax").value);
      selectedIds.forEach((id) => {
        const grp = groups.find((g) => g.id === id);
        if (!grp) return;
        const cfg = getRowConfig(grp);
        if (msg.trim()) cfg.message_text = msg;
        if (delay >= minInterval) cfg.interval_seconds = delay;
        if (max >= 0 && (maxMessagesCap === 0 || max <= maxMessagesCap)) cfg.max_messages = max;
      });
      renderTable();
      toast(`Applied settings to ${selectedIds.size} selected group(s).`, "info");
    });

    document.getElementById("mgStartSelectedBtn").addEventListener("click", async () => {
      const alertEl = document.getElementById("mgAlert");
      hideAlert(alertEl);
      if (!selectedIds.size) {
        showAlert(alertEl, "Select at least one group checkbox first.", "error");
        return;
      }
      const accountId = Number(document.getElementById("mgAccountSelect").value);
      const tasksPayload = Array.from(selectedIds)
        .map((id) => groups.find((g) => g.id === id))
        .filter(Boolean)
        .map((g) => {
          const cfg = getRowConfig(g);
          return {
            account_id: accountId,
            thread_id: g.id,
            thread_title: g.name,
            message_text: cfg.message_text.trim(),
            interval_seconds: cfg.interval_seconds,
            max_messages: cfg.max_messages,
          };
        });

      try {
        const res = await api("/api/tasks/multi/start", {
          method: "POST",
          body: JSON.stringify({ account_id: accountId, tasks: tasksPayload }),
        });
        (res.started || []).forEach((t) => {
          const grp = groups.find((g) => g.id === t.thread_id);
          if (grp) grp.task = t;
        });
        renderTable();
        if (res.errors && res.errors.length) {
          const msg = `Started ${res.started.length} task(s); ${res.errors.length} failed (${res.errors[0].error}).`;
          showAlert(alertEl, msg, "info");
          toast(msg, "warning");
        } else {
          toast(`Started ${res.started.length} group task(s).`, "success");
        }
      } catch (err) {
        const summary =
          err.data && err.data.errors && err.data.errors.length
            ? err.data.errors.map((e) => `${e.thread_id}: ${e.error}`).join(" | ")
            : err.message;
        showAlert(alertEl, summary, "error");
        toast(summary, "error");
      }
    });

    document.getElementById("mgStopSelectedBtn").addEventListener("click", async () => {
      if (!selectedIds.size) {
        toast("Select at least one group to stop.", "warning");
        return;
      }
      const accountId = document.getElementById("mgAccountSelect").value;
      let count = 0;
      for (const id of selectedIds) {
        try {
          const res = await api(`/api/tasks/${encodeURIComponent(`${accountId}:${id}`)}/stop`, { method: "POST" });
          const grp = groups.find((g) => g.id === id);
          if (grp) grp.task = res.task;
          count++;
        } catch {
          // ignore if task wasn't running
        }
      }
      renderTable();
      toast(`Stop signal sent for ${count} selected group(s).`, "warning");
    });
  });
})();
