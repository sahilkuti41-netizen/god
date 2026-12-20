/* Group Name Changer page */
(function () {
  const { api, on, toast, showAlert, hideAlert, escapeHtml, statusPillClass, humanStatus, attachLiveConsole } = window.IGPanel;

  let accounts = [];
  let groups = [];
  let selectedGroup = null;
  let currentTaskId = null;
  let minRenameDelay = 30;
  let defaultRenameDelay = 60;

  function renderAccounts() {
    const sel = document.getElementById("grAccountSelect");
    if (!accounts.length) {
      sel.innerHTML = '<option value="">No accounts connected</option>';
      return;
    }
    sel.innerHTML = accounts
      .map(
        (a) =>
          `<option value="${a.id}" ${a.is_active ? "selected" : ""}>@${escapeHtml(a.username)} (${escapeHtml(humanStatus(a.status))})</option>`
      )
      .join("");
  }

  function renderGroups() {
    const list = document.getElementById("grGroupList");
    if (!groups.length) {
      list.innerHTML = '<div class="empty-cell">No group conversations found.</div>';
      return;
    }
    list.innerHTML = groups
      .map((g) => {
        const isSel = selectedGroup && selectedGroup.id === g.id;
        const badge = g.rename_task
          ? `<span class="pill ${statusPillClass(g.rename_task.status)}">${escapeHtml(humanStatus(g.rename_task.status))}</span>`
          : `<span class="pill pill-muted">${g.member_count} members</span>`;
        return `
          <button type="button" class="group-option ${isSel ? "selected" : ""}" data-gr-id="${escapeHtml(g.id)}">
            <div style="min-width:0;">
              <div style="font-weight:600; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${escapeHtml(g.name)}</div>
              <div class="mono muted">ID: ${escapeHtml(g.id)}</div>
            </div>
            ${badge}
          </button>`;
      })
      .join("");

    list.querySelectorAll("[data-gr-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-gr-id");
        const grp = groups.find((g) => g.id === id);
        if (grp) selectGroup(grp);
      });
    });
  }

  function selectGroup(group) {
    selectedGroup = group;
    document.getElementById("grSelectedName").textContent = group.name;
    document.getElementById("grSelectedId").textContent = `ID: ${group.id}`;
    document.getElementById("grCurrentTitle").textContent = group.name;
    const accountId = document.getElementById("grAccountSelect").value;
    currentTaskId = accountId ? `${accountId}:${group.id}:rename` : null;
    updateTaskUI(group.rename_task || null);
    renderGroups();
  }

  function updateTaskUI(task) {
    const pill = document.getElementById("grStatusPill");
    const startBtn = document.getElementById("grStartBtn");
    const stopBtn = document.getElementById("grStopBtn");
    const countEl = document.getElementById("grRenameCount");
    const errEl = document.getElementById("grErrorCount");
    const titleEl = document.getElementById("grCurrentTitle");
    const alertEl = document.getElementById("grTaskAlert");

    if (!task) {
      pill.className = "pill pill-muted";
      pill.textContent = "Idle";
      startBtn.disabled = false;
      stopBtn.disabled = true;
      countEl.textContent = "0";
      errEl.textContent = "0";
      return;
    }

    pill.className = `pill ${statusPillClass(task.status)}`;
    pill.textContent = humanStatus(task.status);
    startBtn.disabled = Boolean(task.is_active);
    stopBtn.disabled = !task.is_active;
    countEl.textContent = task.max_messages === 0 ? `${task.sent_count} / ∞` : `${task.sent_count} / ${task.max_messages}`;
    errEl.textContent = task.error_count ?? 0;
    if (task.thread_title) titleEl.textContent = task.thread_title;
    if (task.last_error) showAlert(alertEl, task.last_error, "error");
  }

  function syncUnlimitedUI() {
    const unlimited = document.getElementById("grUnlimited").checked;
    const input = document.getElementById("grMaxRenames");
    input.disabled = unlimited;
    if (unlimited) input.value = "0";
    else if (Number(input.value) <= 0) input.value = "10";
  }

  async function fetchGroups() {
    const alertEl = document.getElementById("grFetchAlert");
    hideAlert(alertEl);
    const accountId = document.getElementById("grAccountSelect").value;
    if (!accountId) {
      showAlert(alertEl, "Connect an Instagram account on the Accounts page first.", "error");
      return;
    }
    const btn = document.getElementById("grFetchBtn");
    btn.disabled = true;
    btn.textContent = "Fetching…";
    try {
      const res = await api(`/api/groups?account_id=${encodeURIComponent(accountId)}&include_all=0`);
      groups = res.groups || [];
      renderGroups();
      if (selectedGroup) {
        const match = groups.find((g) => g.id === selectedGroup.id);
        if (match) selectGroup(match);
      }
      toast(`Loaded ${groups.length} group(s).`, "success");
    } catch (err) {
      showAlert(alertEl, err.message, "error");
      toast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Fetch Groups";
    }
  }

  on("task_update", (task) => {
    if (task.task_type !== "rename") return;
    const grp = groups.find((g) => g.id === task.thread_id);
    if (grp) {
      grp.rename_task = task;
      if (task.thread_title) grp.name = task.thread_title;
    }
    renderGroups();
    if (currentTaskId === task.task_id) {
      document.getElementById("grSelectedName").textContent = task.thread_title;
      updateTaskUI(task);
    }
  });

  document.addEventListener("DOMContentLoaded", async () => {
    const liveConsole = attachLiveConsole(
      document.getElementById("grLogConsole"),
      document.getElementById("grClearLogsBtn")
    );

    try {
      const overview = await api("/api/overview");
      accounts = overview.accounts || [];
      minRenameDelay = overview.settings.min_rename_delay_seconds || overview.limits.min_rename_delay_seconds || 30;
      defaultRenameDelay = Math.max(minRenameDelay, overview.settings.default_rename_delay_seconds || 60);

      document.getElementById("grRenameDelay").min = minRenameDelay;
      document.getElementById("grRenameDelay").value = defaultRenameDelay;
      document.getElementById("grMinDelayHint").textContent = `Minimum ${minRenameDelay}s enforced`;
      renderAccounts();
      if (liveConsole) liveConsole.setLogs(overview.recent_logs || []);
    } catch (err) {
      toast(err.message, "error");
    }

    syncUnlimitedUI();
    document.getElementById("grUnlimited").addEventListener("change", syncUnlimitedUI);
    document.getElementById("grFetchBtn").addEventListener("click", fetchGroups);

    document.getElementById("grTaskForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const alertEl = document.getElementById("grTaskAlert");
      hideAlert(alertEl);
      if (!selectedGroup) {
        showAlert(alertEl, "Fetch and select a group first.", "error");
        return;
      }
      const accountId = Number(document.getElementById("grAccountSelect").value);
      const titles = document.getElementById("grTitlesInput").value.trim();
      const renameDelay = Number(document.getElementById("grRenameDelay").value);
      const unlimited = document.getElementById("grUnlimited").checked;
      const maxRenames = unlimited ? 0 : Number(document.getElementById("grMaxRenames").value);

      try {
        const res = await api("/api/tasks/rename/start", {
          method: "POST",
          body: JSON.stringify({
            account_id: accountId,
            thread_id: selectedGroup.id,
            thread_title: selectedGroup.name,
            titles,
            rename_delay_seconds: renameDelay,
            max_renames: maxRenames,
          }),
        });
        currentTaskId = res.task.task_id;
        selectedGroup.rename_task = res.task;
        updateTaskUI(res.task);
        showAlert(alertEl, `Started group name changer for "${selectedGroup.name}".`, "success");
        toast("Name changer task started.", "success");
      } catch (err) {
        showAlert(alertEl, err.message, "error");
        toast(err.message, "error");
      }
    });

    document.getElementById("grStopBtn").addEventListener("click", async () => {
      if (!currentTaskId) return;
      try {
        const res = await api(`/api/tasks/${encodeURIComponent(currentTaskId)}/stop`, { method: "POST" });
        updateTaskUI(res.task);
        toast("Stopping rename task…", "warning");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    document.getElementById("grRenameNowBtn").addEventListener("click", async () => {
      const alertEl = document.getElementById("grTaskAlert");
      hideAlert(alertEl);
      if (!selectedGroup) {
        showAlert(alertEl, "Fetch and select a group first.", "error");
        return;
      }
      const lines = document.getElementById("grTitlesInput").value
        .split(/\r?\n/)
        .map((l) => l.trim())
        .filter(Boolean);
      if (!lines.length) {
        showAlert(alertEl, "Enter a new group name on the first line.", "error");
        return;
      }
      const btn = document.getElementById("grRenameNowBtn");
      btn.disabled = true;
      btn.textContent = "Renaming…";
      try {
        const res = await api("/api/groups/rename-now", {
          method: "POST",
          body: JSON.stringify({
            account_id: Number(document.getElementById("grAccountSelect").value),
            thread_id: selectedGroup.id,
            new_title: lines[0],
          }),
        });
        selectedGroup.name = res.new_title;
        document.getElementById("grSelectedName").textContent = res.new_title;
        document.getElementById("grCurrentTitle").textContent = res.new_title;
        renderGroups();
        showAlert(alertEl, `Group renamed to "${res.new_title}".`, "success");
        toast("Group renamed successfully.", "success");
      } catch (err) {
        showAlert(alertEl, err.message, "error");
        toast(err.message, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "Rename Now (Once)";
      }
    });
  });
})();
