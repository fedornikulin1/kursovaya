(() => {
  const content = document.querySelector(".messenger-page .main-content, .campus-chat");
  const actions = document.querySelector(".floating-actions");
  if (!content || !actions) return;

  const mobile = matchMedia("(max-width: 700px)");
  const launcher = actions.querySelector(".support-launcher");
  const toTop = actions.querySelector(".scroll-to-top");
  let composer;
  let offset = 0;
  let frame = 0;

  function positionActions() {
    frame = 0;
    let nextOffset = 0;
    if (mobile.matches && composer) {
      const area = composer.getBoundingClientRect();
      const base = launcher.getBoundingClientRect();
      const bottom = base.bottom - offset;
      const height = toTop.classList.contains("is-visible") ? actions.offsetHeight : base.height;
      const top = bottom - height;
      if (area.width && area.right > base.left && area.left < base.right &&
          area.top < bottom + 8 && area.bottom > top) {
        nextOffset = Math.min(0, Math.max(8 - top, area.top - bottom - 8));
      }
    }
    if (nextOffset !== offset) {
      offset = nextOffset;
      actions.style.setProperty("--chat-action-offset", `${offset}px`);
    }
  }

  function update() {
    if (!frame) frame = requestAnimationFrame(positionActions);
  }

  const resize = new ResizeObserver(update);
  function observeComposer() {
    resize.disconnect();
    resize.observe(content.querySelector("[data-messenger]") || content);
    composer = content.querySelector(".campus-chat-compose, .messenger-composer-wrap");
    if (composer) resize.observe(composer);
    update();
  }
  document.body.classList.add("chat-actions-positioned");
  window.addEventListener("scroll", update, { passive: true });
  window.addEventListener("resize", update);
  mobile.addEventListener("change", update);
  window.visualViewport?.addEventListener("resize", update);
  if (document.body.classList.contains("messenger-page")) {
    new MutationObserver(observeComposer).observe(content, { childList: true });
  }
  observeComposer();
})();

(() => {
  const input = document.querySelector("[data-faq-search]");
  if (!input) return;
  let topic = "all";
  const filter = () => {
    const query = input.value.trim().toLocaleLowerCase("ru");
    let visible = 0;
    document.querySelectorAll("[data-faq]").forEach((item) => {
      item.hidden =
        (topic !== "all" && item.dataset.topic !== topic) ||
        !item.textContent.toLocaleLowerCase("ru").includes(query);
      if (!item.hidden) visible++;
    });
    document.querySelector("[data-faq-empty]").hidden = visible > 0;
  };
  input.addEventListener("input", filter);
  document.querySelectorAll("[data-faq-topic]").forEach((button) =>
    button.addEventListener("click", () => {
      topic = button.dataset.faqTopic;
      document.querySelectorAll("[data-faq-topic]").forEach((item) => {
        const active = item === button;
        item.classList.toggle("is-active", active);
        item.setAttribute("aria-pressed", String(active));
      });
      filter();
    }),
  );
})();
