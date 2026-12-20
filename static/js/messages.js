/* Message Configuration / Templates page */
(function () {
  const { api, toast, showAlert, hideAlert, escapeHtml } = window.IGPanel;
  let templates = [];
  let minInterval = 30;

  function updateCharCount() {
    document.getElementById("tplCharCount").textContent = document.getElementById("tplContent").value.length;
  }

  function resetForm() {
    document.getElementById("tplEditId").value = "";
    document.getElementById("tplName").value = "";
    document.getElementById("tplContent").value = "";
    document.getElementById("tplInterval").value = Math.max(minInterval, 60);
    document.getElementById("tplFormTitle").textContent = "Create Message Template";
    document.getElementById("tplSaveBtn").textContent = "Save Template";
    document.getElementById("tplCancelBtn").classList.add("hidden");
    updateCharCount();
  }

  function renderTemplates() {
    const list = document.getElementById("tplList");
    if (!templates.length) {
      list.innerHTML = '<div class="empty-cell">No message templates saved yet.</div>';
      return;
    }
    list.innerHTML = templates
      .map(
        (t) => `
        <div class="list-item">
          <div style="flex:1; min-width:0;">
            <div class="list-item-title">
              <span>${escapeHtml(t.name)}</span>
              <span class="pill pill-muted">${t.default_interval}s delay</span>
            </div>
            <div class="list-item-meta" style="white-space:pre-wrap; margin-top:6px;">${escapeHtml(t.content)}</div>
          </div>
          <div class="btn-row">
            <button class="btn btn-secondary btn-sm" data-edit="${t.id}">Edit</button>
            <button class="btn btn-danger btn-sm" data-delete="${t.id}">Delete</button>
          </div>
        </div>`
      )
      .join("");

    list.querySelectorAll("[data-edit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = Number(btn.getAttribute("data-edit"));
        const tpl = templates.find((t) => t.id === id);
        if (!tpl) return;
        document.getElementById("tplEditId").value = tpl.id;
        document.getElementById("tplName").value = tpl.name;
        document.getElementById("tplContent").value = tpl.content;
        document.getElementById("tplInterval").value = Math.max(minInterval, tpl.default_interval);
        document.getElementById("tplFormTitle").textContent = `Edit "${tpl.name}"`;
        document.getElementById("tplSaveBtn").textContent = "Update Template";
        document.getElementById("tplCancelBtn").classList.remove("hidden");
        updateCharCount();
      });
    });

    list.querySelectorAll("[data-delete]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-delete");
        try {
          await api(`/api/templates/${id}`, { method: "DELETE" });
          toast("Template deleted.", "warning");
          await loadTemplates();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  async function loadTemplates() {
    try {
      const res = await api("/api/templates");
      templates = res.templates || [];
      renderTemplates();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  document.addEventListener("DOMContentLoaded", async () => {
    try {
      const overview = await api("/api/overview");
      minInterval = overview.settings.min_interval_seconds || overview.limits.min_interval_seconds || 30;
      document.getElementById("tplInterval").min = minInterval;
      document.getElementById("tplInterval").value = Math.max(
        minInterval,
        overview.settings.default_interval_seconds || 60
      );
    } catch {
      // keep default
    }

    await loadTemplates();
    document.getElementById("tplContent").addEventListener("input", updateCharCount);
    document.getElementById("tplCancelBtn").addEventListener("click", resetForm);

    document.getElementById("tplForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const alertEl = document.getElementById("tplAlert");
      hideAlert(alertEl);
      const editId = document.getElementById("tplEditId").value;
      const payload = {
        name: document.getElementById("tplName").value.trim(),
        content: document.getElementById("tplContent").value.trim(),
        default_interval: Number(document.getElementById("tplInterval").value),
      };
      try {
        if (editId) {
          await api(`/api/templates/${editId}`, { method: "PUT", body: JSON.stringify(payload) });
          toast("Template updated.", "success");
        } else {
          await api("/api/templates", { method: "POST", body: JSON.stringify(payload) });
          toast("Template saved.", "success");
        }
        resetForm();
        await loadTemplates();
      } catch (err) {
        showAlert(alertEl, err.message, "error");
      }
    });
  });
})();
