/* Optional enhancements. All forms also submit normally with CSRF protection. */
(() => {
  const study = document.querySelector('[name="is_study"]');
  const settings = document.querySelector("[data-study-settings]");
  if (study && settings) {
    const update = () => {
      settings.hidden = !study.checked;
      const subject = settings.querySelector('[name="subject"]');
      if (subject) subject.required = study.checked;
    };
    study.addEventListener("change", update);
    update();
  }
  // The current dialog is replaced when switching conversations; delegate and rediscover it.
  document.addEventListener("input", (event) => {
    const panel = event.target.closest("[data-meeting-panel]");
    if (panel) panel.dataset.dirty = "true";
  });
  function showMeeting(card) {
    card.closest("[data-meeting-panel]").open = true;
    card.focus({ preventScroll: true });
    card.scrollIntoView({ block: "nearest" });
  }
  async function loadMeetingPanel(url) {
    const response = await fetch(url, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    if (!response.ok || response.redirected) return null;
    return response.json();
  }
  function replaceMeetingPanel(panel, html) {
    const next = new DOMParser().parseFromString(html, "text/html").querySelector("[data-meeting-panel]");
    if (!next) return null;
    next.open = panel.open;
    window.destroySiteCalendars?.(panel);
    panel.replaceWith(next);
    window.enhanceSiteSelects?.(next);
    window.enhanceSiteCalendars?.(next);
    return next;
  }
  document.addEventListener("click", async (event) => {
    const link = event.target.closest("[data-meeting-link]");
    if (!link || event.defaultPrevented || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const panel = document.querySelector("[data-meeting-panel]");
    const target = document.getElementById(`meeting-${link.dataset.meetingLink}`);
    if (target) {
      event.preventDefault();
      showMeeting(target);
    } else if (panel && !panel.dataset.dirty) {
      event.preventDefault();
      const url = new URL(panel.dataset.meetingUrl, location.origin);
      url.searchParams.set("meeting", link.dataset.meetingLink);
      try {
        const data = await loadMeetingPanel(url);
        if (!link.isConnected) return;
        const current = document.querySelector("[data-meeting-panel]");
        if (!current || current.dataset.dirty) return;
        if (data) replaceMeetingPanel(current, data.html);
        const target = document.getElementById(`meeting-${link.dataset.meetingLink}`);
        if (target) {
          showMeeting(target);
          return;
        }
      } catch {
        if (!link.isConnected) return;
      }
      location.assign(link.href);
    }
  });
  document.addEventListener("click", (event) => {
    const panel = document.querySelector("[data-meeting-panel][open]");
    if (!panel) return;
    if (event.target.closest("[data-meeting-close]")) {
      panel.open = false;
    } else if (
      !panel.contains(event.target) &&
      !event.target.closest("[data-meeting-link]") &&
      !event.target.closest(".flatpickr-calendar")
    ) {
      panel.open = false;
    }
  });
  document.addEventListener("keydown", (event) => {
    if (
      event.key !== "Escape" ||
      document.querySelector(".flatpickr-calendar.open")
    )
      return;
    const panel = document.querySelector("[data-meeting-panel][open]");
    if (panel) {
      panel.open = false;
      panel.querySelector("summary")?.focus();
    }
  });
  let polling = false;
  async function refreshMeeting() {
    const panel = document.querySelector("[data-meeting-panel]");
    if (
      !panel ||
      polling ||
      document.hidden ||
      panel.dataset.dirty ||
      panel.contains(document.activeElement)
    )
      return;
    polling = true;
    try {
      const data = await loadMeetingPanel(panel.dataset.meetingUrl);
      if (
        !data ||
        !panel.isConnected ||
        panel.dataset.dirty ||
        panel.contains(document.activeElement) ||
        data.revision === panel.dataset.revision
      )
        return;
      replaceMeetingPanel(panel, data.html);
    } catch {
      /* Keep the last known state during a temporary network failure. */
    } finally {
      polling = false;
    }
  }
  setInterval(refreshMeeting, 15000);
  document.addEventListener("visibilitychange", refreshMeeting);
})();
