/* Single Group Management page */
(function () {
  const { api, on, toast, showAlert, hideAlert, escapeHtml, statusPillClass, humanStatus, attachLiveConsole } = window.IGPanel;

  let accounts = [];
  let groups = [];
  let templates = [];
  let selectedGroup = null;
  let currentTaskId = null;
  let minInterval = 30;
  let maxMessagesCap = 0;

  function renderAccountOptions() {
    const sel = document.getElementById("sgAccountSelect");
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

  function renderTemplateOptions() {
    const sel = document.getElementById("sgTemplateSelect");
    sel.innerHTML =
      '<option value="">Load template…</option>' +
      templates.map((t) => `<option value="${t.id}">${escapeHtml(t.name)}</option>`).join("");
  }

  function renderGroups() {
    const list = document.getElementById("sgGroupList");
    if (!groups.length) {
      list.innerHTML = '<div class="empty-cell">No group conversations found. Try checking "Include direct 1-to-1 chats".</div>';
      return;
    }
    list.innerHTML = groups
      .map((g) => {
        const isSel = selectedGroup && selectedGroup.id === g.id;
        const badge = g.task
          ? `<span class="pill ${statusPillClass(g.task.status)}">${escapeHtml(humanStatus(g.task.status))}</span>`
          : `<span class="pill pill-muted">${g.member_count} members</span>`;
        return `
          <button type="button" class="group-option ${isSel ? "selected" : ""}" data-group-id="${escapeHtml(g.id)}">
            <div style="min-width:0;">
              <div style="font-weight:600; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${escapeHtml(g.name)}</div>
              <div class="mono muted">ID: ${escapeHtml(g.id)}</div>
            </div>
            ${badge}
          </button>`;
      })
      .join("");

    list.querySelectorAll("[data-group-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-group-id");
        const grp = groups.find((g) => g.id === id);
        if (grp) selectGroup(grp);
      });
    });
  }

  function selectGroup(group) {
    selectedGroup = group;
    document.getElementById("sgSelectedName").textContent = group.name;
    document.getElementById("sgSelectedId").textContent = `ID: ${group.id}`;

    const accountId = document.getElementById("sgAccountSelect").value;
    currentTaskId = accountId ? `${accountId}:${group.id}` : null;

    if (group.saved_config) {
      document.getElementById("sgMessage").value = group.saved_config.message_text || "";
      document.getElementById("sgInterval").value = Math.max(
        minInterval,
        group.saved_config.interval_seconds || minInterval
      );
      const savedMax = Number(group.saved_config.max_messages ?? 0);
      const unlimitedCb = document.getElementById("sgUnlimited");
      const maxInput = document.getElementById("sgMaxMessages");
      if (savedMax === 0) {
        unlimitedCb.checked = true;
        maxInput.value = "0";
        maxInput.disabled = true;
      } else {
        unlimitedCb.checked = false;
        maxInput.disabled = false;
        maxInput.value = maxMessagesCap > 0 ? Math.min(maxMessagesCap, savedMax) : savedMax;
      }
      updateCharCount();
    }
    updateTaskMetrics(group.task || null);
    renderGroups();
  }

  function updateTaskMetrics(task) {
    const pill = document.getElementById("sgTaskStatusPill");
    const startBtn = document.getElementById("sgStartBtn");
    const stopBtn = document.getElementById("sgStopBtn");
    const sentEl = document.getElementById("sgSentCount");
    const errEl = document.getElementById("sgErrorCount");
    const msgIdEl = document.getElementById("sgLastMsgId");
    const alertEl = document.getElementById("sgTaskAlert");

    if (!task) {
      pill.className = "pill pill-muted";
      pill.textContent = "Idle";
      startBtn.disabled = false;
      stopBtn.disabled = true;
      sentEl.textContent = "0";
      errEl.textContent = "0";
      msgIdEl.textContent = "—";
      return;
    }
    pill.className = `pill ${statusPillClass(task.status)}`;
    pill.textContent = humanStatus(task.status);
    startBtn.disabled = Boolean(task.is_active);
    stopBtn.disabled = !task.is_active;
    sentEl.textContent = task.max_messages === 0 ? `${task.sent_count ?? 0} / ∞` : `${task.sent_count ?? 0} / ${task.max_messages}`;
    errEl.textContent = task.error_count ?? 0;
    msgIdEl.textContent = task.last_message_id ? task.last_message_id.slice(-10) : "—";
    if (task.last_error) {
      showAlert(alertEl, task.last_error, "error");
    }
  }

  function updateCharCount() {
    const msg = document.getElementById("sgMessage").value;
    document.getElementById("sgCharCount").textContent = msg.length;
  }

  async function fetchGroups() {
    const fetchAlert = document.getElementById("sgFetchAlert");
    hideAlert(fetchAlert);
    const accountId = document.getElementById("sgAccountSelect").value;
    const includeAll = document.getElementById("sgIncludeAll").checked ? "1" : "0";
    if (!accountId) {
      showAlert(fetchAlert, "Connect an Instagram account on the Accounts page first.", "error");
      return;
    }
    const btn = document.getElementById("sgFetchBtn");
    btn.disabled = true;
    btn.textContent = "Fetching…";
    try {
      const res = await api(`/api/groups?account_id=${encodeURIComponent(accountId)}&include_all=${includeAll}`);
      groups = res.groups || [];
      renderGroups();
      if (selectedGroup) {
        const match = groups.find((g) => g.id === selectedGroup.id);
        if (match) selectGroup(match);
      }
      toast(`Loaded ${groups.length} conversation(s).`, "success");
    } catch (err) {
      showAlert(fetchAlert, err.message, "error");
      toast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Fetch Groups";
    }
  }

  on("task_update", (task) => {
    if (task.task_type && task.task_type !== "message") return;
    const grp = groups.find((g) => g.id === task.thread_id);
    if (grp) grp.task = task;
    renderGroups();
    if (currentTaskId === task.task_id) {
      updateTaskMetrics(task);
    }
  });

  function syncUnlimitedUI() {
    const unlimited = document.getElementById("sgUnlimited").checked;
    const maxInput = document.getElementById("sgMaxMessages");
    maxInput.disabled = unlimited;
    if (unlimited) maxInput.value = "0";
    else if (Number(maxInput.value) <= 0) maxInput.value = "10";
  }

  document.addEventListener("DOMContentLoaded", async () => {
    const liveConsole = attachLiveConsole(
      document.getElementById("sgLogConsole"),
      document.getElementById("sgClearLogsBtn")
    );

    try {
      const [overview, tplRes] = await Promise.all([api("/api/overview"), api("/api/templates")]);
      accounts = overview.accounts || [];
      templates = tplRes.templates || [];
      minInterval = overview.settings.min_interval_seconds || overview.limits.min_interval_seconds || 30;
      maxMessagesCap = Number(overview.settings.max_messages_per_task ?? overview.limits.max_messages_per_task ?? 0);

      document.getElementById("sgInterval").min = minInterval;
      document.getElementById("sgInterval").value = Math.max(
        minInterval,
        overview.settings.default_interval_seconds || 60
      );
      document.getElementById("sgMinIntervalHint").textContent = `Minimum ${minInterval}s enforced`;
      if (maxMessagesCap > 0) {
        document.getElementById("sgMaxMessages").max = maxMessagesCap;
        document.getElementById("sgUnlimited").checked = false;
        document.getElementById("sgMaxMessages").value = Math.min(10, maxMessagesCap);
      } else {
        document.getElementById("sgUnlimited").checked = true;
      }
      syncUnlimitedUI();
      document.getElementById("sgIncludeAll").checked = Boolean(
        overview.settings.include_all_threads_default
      );
      if (overview.settings.default_message) {
        document.getElementById("sgMessage").value = overview.settings.default_message;
        updateCharCount();
      }
      renderAccountOptions();
      renderTemplateOptions();
      if (liveConsole) liveConsole.setLogs(overview.recent_logs || []);
    } catch (err) {
      toast(err.message, "error");
    }

    document.getElementById("sgUnlimited").addEventListener("change", syncUnlimitedUI);

    document.getElementById("sgFetchBtn").addEventListener("click", fetchGroups);
    document.getElementById("sgMessage").addEventListener("input", updateCharCount);

    document.getElementById("sgTemplateSelect").addEventListener("change", (e) => {
      const tpl = templates.find((t) => String(t.id) === e.target.value);
      if (!tpl) return;
      document.getElementById("sgMessage").value = tpl.content;
      document.getElementById("sgInterval").value = Math.max(minInterval, tpl.default_interval || minInterval);
      updateCharCount();
      toast(`Loaded template "${tpl.name}".`, "info");
    });

    document.getElementById("sgTaskForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const alertEl = document.getElementById("sgTaskAlert");
      hideAlert(alertEl);
      if (!selectedGroup) {
        showAlert(alertEl, "Please fetch and select a group first.", "error");
        return;
      }
      const accountId = Number(document.getElementById("sgAccountSelect").value);
      const messageText = document.getElementById("sgMessage").value.trim();
      const intervalSeconds = Number(document.getElementById("sgInterval").value);
      const maxMessages = document.getElementById("sgUnlimited").checked
        ? 0
        : Number(document.getElementById("sgMaxMessages").value);

      try {
        const res = await api("/api/tasks/single/start", {
          method: "POST",
          body: JSON.stringify({
            account_id: accountId,
            thread_id: selectedGroup.id,
            thread_title: selectedGroup.name,
            message_text: messageText,
            interval_seconds: intervalSeconds,
            max_messages: maxMessages,
          }),
        });
        currentTaskId = res.task.task_id;
        updateTaskMetrics(res.task);
        showAlert(alertEl, `Started task for "${selectedGroup.name}".`, "success");
        toast("Single group task started.", "success");
      } catch (err) {
        showAlert(alertEl, err.message, "error");
        toast(err.message, "error");
      }
    });

    document.getElementById("sgStopBtn").addEventListener("click", async () => {
      if (!currentTaskId) return;
      try {
        const res = await api(`/api/tasks/${encodeURIComponent(currentTaskId)}/stop`, { method: "POST" });
        updateTaskMetrics(res.task);
        toast("Stopping task…", "warning");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    document.getElementById("sgSaveConfigBtn").addEventListener("click", async () => {
      const alertEl = document.getElementById("sgTaskAlert");
      hideAlert(alertEl);
      if (!selectedGroup) {
        showAlert(alertEl, "Select a group before saving its configuration.", "error");
        return;
      }
      try {
        await api("/api/group-configs", {
          method: "POST",
          body: JSON.stringify({
            account_id: Number(document.getElementById("sgAccountSelect").value),
            thread_id: selectedGroup.id,
            thread_title: selectedGroup.name,
            message_text: document.getElementById("sgMessage").value.trim(),
            interval_seconds: Number(document.getElementById("sgInterval").value),
            max_messages: document.getElementById("sgUnlimited").checked
              ? 0
              : Number(document.getElementById("sgMaxMessages").value),
            mode: "single",
          }),
        });
        showAlert(alertEl, "Group configuration saved.", "success");
        toast("Configuration saved.", "success");
      } catch (err) {
        showAlert(alertEl, err.message, "error");
      }
    });
  });
})();
