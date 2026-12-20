/* Settings page */
(function () {
  const { api, toast, showAlert, hideAlert } = window.IGPanel;

  async function loadSettings() {
    try {
      const res = await api("/api/settings");
      const s = res.settings;
      const env = res.env_info;

      document.getElementById("setMinInterval").value = s.min_interval_seconds;
      document.getElementById("setMinInterval").min = env.hard_min_interval;
      document.getElementById("hardMinHint").textContent = `Server floor: ${env.hard_min_interval}s`;
      document.getElementById("setDefInterval").value = s.default_interval_seconds;
      document.getElementById("setMinRenameDelay").value = s.min_rename_delay_seconds;
      document.getElementById("setMinRenameDelay").min = env.hard_min_rename_delay;
      document.getElementById("hardMinRenameHint").textContent = `Server floor: ${env.hard_min_rename_delay}s`;
      document.getElementById("setDefRenameDelay").value = s.default_rename_delay_seconds;
      document.getElementById("setMaxMessages").value = s.max_messages_per_task;
      if (env.hard_max_messages > 0) document.getElementById("setMaxMessages").max = env.hard_max_messages;
      document.getElementById("setFetchLimit").value = s.groups_fetch_limit;
      document.getElementById("setDefaultMsg").value = s.default_message || "";
      document.getElementById("setIncludeAll").checked = Boolean(s.include_all_threads_default);

      document.getElementById("envMode").textContent = env.env;
      document.getElementById("envPassword").textContent = env.panel_password_set ? "Enabled" : "Disabled";
      document.getElementById("envEncKey").textContent = env.encryption_key_env ? "Configured via Env" : "Local key file";
      document.getElementById("envDataDir").textContent = env.data_dir;
      document.getElementById("envHardMin").textContent = `${env.hard_min_interval}s`;
      document.getElementById("envHardMax").textContent = env.hard_max_messages === 0 ? "Unlimited (0)" : env.hard_max_messages;
    } catch (err) {
      toast(err.message, "error");
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    loadSettings();

    document.getElementById("settingsForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const alertEl = document.getElementById("settingsAlert");
      hideAlert(alertEl);
      const payload = {
        min_interval_seconds: Number(document.getElementById("setMinInterval").value),
        default_interval_seconds: Number(document.getElementById("setDefInterval").value),
        min_rename_delay_seconds: Number(document.getElementById("setMinRenameDelay").value),
        default_rename_delay_seconds: Number(document.getElementById("setDefRenameDelay").value),
        max_messages_per_task: Number(document.getElementById("setMaxMessages").value),
        groups_fetch_limit: Number(document.getElementById("setFetchLimit").value),
        default_message: document.getElementById("setDefaultMsg").value.trim(),
        include_all_threads_default: document.getElementById("setIncludeAll").checked,
      };
      try {
        await api("/api/settings", { method: "POST", body: JSON.stringify(payload) });
        showAlert(alertEl, "Settings saved successfully.", "success");
        toast("Settings saved.", "success");
      } catch (err) {
        showAlert(alertEl, err.message, "error");
        toast(err.message, "error");
      }
    });
  });
})();
