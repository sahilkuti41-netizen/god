/* Accounts management page */
(function () {
  const { api, on, toast, showAlert, hideAlert, escapeHtml, statusPillClass, humanStatus, updateHeaderAccount } = window.IGPanel;

  function renderAccounts(accounts) {
    const container = document.getElementById("accountsList");
    if (!accounts || !accounts.length) {
      container.innerHTML = '<div class="empty-cell">No Instagram accounts connected yet.</div>';
      return;
    }

    container.innerHTML = accounts
      .map((acct) => {
        const pillCls = statusPillClass(acct.status);
        const activeClass = acct.is_active ? "active-item" : "";
        const errHtml = acct.last_error
          ? `<div class="list-item-meta text-danger">${escapeHtml(acct.last_error)}</div>`
          : "";
        return `
          <div class="list-item ${activeClass}">
            <div style="min-width:0; flex:1;">
              <div class="list-item-title">
                <span>@${escapeHtml(acct.username)}</span>
                <span class="pill ${pillCls}">${escapeHtml(humanStatus(acct.status))}</span>
                ${acct.is_active ? '<span class="pill pill-info">Active</span>' : ""}
              </div>
              <div class="list-item-meta">
                IG User ID: <span class="mono">${escapeHtml(acct.ig_user_id)}</span>
                ${acct.full_name ? ` · ${escapeHtml(acct.full_name)}` : ""}
              </div>
              ${errHtml}
            </div>
            <div class="btn-row wrap">
              ${!acct.is_active ? `<button class="btn btn-secondary btn-sm" data-activate="${acct.id}">Use</button>` : ""}
              <button class="btn btn-ghost btn-sm" data-verify="${acct.id}">Verify</button>
              <button class="btn btn-danger btn-sm" data-delete="${acct.id}">Remove</button>
            </div>
          </div>`;
      })
      .join("");

    container.querySelectorAll("[data-activate]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-activate");
        btn.disabled = true;
        try {
          const res = await api(`/api/accounts/${id}/activate`, { method: "POST" });
          updateHeaderAccount(res.account);
          toast(`Switched active account to @${res.account.username}.`, "success");
          await loadAccounts();
        } catch (err) {
          toast(err.message, "error");
          btn.disabled = false;
        }
      });
    });

    container.querySelectorAll("[data-verify]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-verify");
        btn.disabled = true;
        btn.textContent = "Checking…";
        try {
          const res = await api(`/api/accounts/${id}/verify`, { method: "POST" });
          toast(`Session verified for @${res.account.username}.`, "success");
        } catch (err) {
          toast(err.message, "error");
        } finally {
          await loadAccounts();
        }
      });
    });

    container.querySelectorAll("[data-delete]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-delete");
        if (!window.confirm("Remove this account and stop any running tasks for it?")) return;
        btn.disabled = true;
        try {
          await api(`/api/accounts/${id}`, { method: "DELETE" });
          toast("Account removed.", "warning");
          await loadAccounts();
        } catch (err) {
          toast(err.message, "error");
          btn.disabled = false;
        }
      });
    });
  }

  async function loadAccounts() {
    try {
      const res = await api("/api/accounts");
      updateHeaderAccount(res.active_account);
      renderAccounts(res.accounts);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  on("accounts_update", (payload) => {
    renderAccounts(payload.accounts);
  });

  document.addEventListener("DOMContentLoaded", () => {
    loadAccounts();

    document.getElementById("refreshAccountsBtn").addEventListener("click", loadAccounts);

    const form = document.getElementById("addAccountForm");
    const feedback = document.getElementById("addAccountFeedback");
    const btn = document.getElementById("addAccountBtn");
    const sessionInput = document.getElementById("sessionIdInput");

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      hideAlert(feedback);
      const sessionId = sessionInput.value.trim();
      const makeActive = document.getElementById("makeActiveCheckbox").checked;
      if (!sessionId) {
        showAlert(feedback, "Please paste a valid Instagram session ID.", "error");
        return;
      }
      btn.disabled = true;
      btn.textContent = "Validating with Instagram…";
      try {
        const res = await api("/api/accounts", {
          method: "POST",
          body: JSON.stringify({ session_id: sessionId, make_active: makeActive }),
        });
        sessionInput.value = "";
        showAlert(
          feedback,
          `Successfully connected @${res.account.username} via Instagrapi Mobile API.`,
          "success"
        );
        toast(`Connected @${res.account.username}.`, "success");
        await loadAccounts();
      } catch (err) {
        showAlert(feedback, err.message, "error");
        toast(err.message, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "Validate & Connect Account";
      }
    });
  });
})();
