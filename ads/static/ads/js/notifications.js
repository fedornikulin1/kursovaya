(() => {
  const menu = document.querySelector("[data-notification-preview]");
  if (!menu) return;

  const bell = menu.querySelector("summary");
  const badge = bell.querySelector("[data-notification-badge]");
  const title = menu.querySelector("#notification-panel-title");
  const list = menu.querySelector("[data-notification-list]");
  const markAll = menu.querySelector("[data-notification-mark-all]");
  const feedback = menu.querySelector("[data-notification-feedback]");
  let refreshVersion = 0;
  let sending = false;

  function showFeedback(message, error = false) {
    feedback.textContent = message;
    feedback.hidden = !message;
    feedback.classList.toggle("is-error", error);
  }

  async function refresh(preview = false, keepFeedback = false) {
    if (document.hidden) return;
    const version = ++refreshVersion;
    if (preview && !list.hasChildNodes()) showFeedback("Загрузка уведомлений…");
    try {
      const response = await fetch(preview ? menu.dataset.notificationPreview : menu.dataset.notificationCount, {
        headers: { Accept: "application/json" },
        redirect: "error",
        signal: AbortSignal.timeout(8000),
      });
      if (!response.ok) throw new Error();
      const { unread, html } = await response.json();
      if (version !== refreshVersion) return;
      badge.textContent = unread > 99 ? "99+" : String(unread);
      badge.hidden = unread === 0;
      bell.setAttribute("aria-label", unread ? `Уведомления, непрочитанных ${unread}` : "Уведомления");
      if (preview) {
        if (list.contains(document.activeElement) || (!unread && markAll.contains(document.activeElement))) {
          title.focus({ preventScroll: true });
        }
        list.innerHTML = html;
        markAll.hidden = unread === 0;
        if (!keepFeedback) showFeedback("");
      }
    } catch {
      if (preview && version === refreshVersion) {
        showFeedback("Не удалось загрузить уведомления. Откройте панель ещё раз.", true);
      }
    }
  }

  menu.addEventListener("toggle", () => {
    if (menu.open && !sending) refresh(true);
  });

  menu.addEventListener("submit", async (event) => {
    const form = event.target;
    if (!form.matches("[data-notification-action]")) return;
    event.preventDefault();
    if (sending) return;
    sending = true;
    showFeedback("");
    form.setAttribute("aria-busy", "true");
    try {
      const response = await fetch(form.getAttribute("action"), {
        method: "POST",
        headers: { Accept: "application/json" },
        body: new FormData(form, event.submitter),
        redirect: "error",
        signal: AbortSignal.timeout(8000),
      });
      const result = await response.json();
      showFeedback(result.message, !response.ok);
      if (response.ok) await refresh(true, true);
    } catch {
      showFeedback("Не удалось выполнить действие. Попробуйте ещё раз.", true);
    } finally {
      sending = false;
      form.removeAttribute("aria-busy");
    }
  });

  const refreshBadge = () => {
    if (!menu.open && !sending) refresh();
  };
  refreshBadge();
  document.addEventListener("visibilitychange", () => {
    if (!sending) refresh(menu.open);
  });
  window.setInterval(refreshBadge, 45000);
})();
