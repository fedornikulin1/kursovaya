(() => {
  const headerMenus = [...document.querySelectorAll("[data-header-menu]")];
  for (const menu of headerMenus) {
    const trigger = menu.querySelector("summary");
    menu.addEventListener("toggle", () => {
      if (menu.open) {
        for (const other of headerMenus) {
          if (other !== menu) other.open = false;
        }
      }
    });
    document.addEventListener("click", (event) => {
      if (!menu.contains(event.target)) menu.open = false;
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && menu.open) {
        menu.open = false;
        trigger.focus();
      }
    });
  }

  const navigation = document.querySelector("[data-header-nav]");
  if (navigation) {
    const underline = navigation.querySelector(".header-nav-underline");
    const current = navigation.querySelector("a[aria-current]");
    let hovered = null;

    const placeUnderline = () => {
      const target = navigation.querySelector("a:focus-visible") || hovered || current;
      const label = target?.querySelector(".header-nav-label");
      const bounds = (label?.offsetWidth ? label : target)?.getBoundingClientRect();
      navigation.classList.toggle("has-underline-target", Boolean(bounds?.width));
      if (!bounds?.width) return;
      const offset = bounds.left - navigation.getBoundingClientRect().left;
      underline.style.setProperty("--underline-offset", `${offset}px`);
      underline.style.setProperty("--underline-width", `${bounds.width}px`);
    };

    navigation.querySelectorAll("a").forEach((link) => {
      link.addEventListener("pointerenter", (event) => {
        if (event.pointerType === "touch") return;
        hovered = link;
        placeUnderline();
      });
    });
    navigation.addEventListener("pointerleave", () => {
      hovered = null;
      placeUnderline();
    });
    navigation.addEventListener("focusin", placeUnderline);
    navigation.addEventListener("focusout", () => queueMicrotask(placeUnderline));
    new ResizeObserver(placeUnderline).observe(navigation);
    navigation.classList.add("has-underline");
    placeUnderline();
  }

  const header = document.querySelector(".site-header");
  if (header) {
    const progress = header.querySelector("[data-scroll-progress]");
    const percent = progress.querySelector("[data-scroll-percent]");
    const scrollToTop = document.querySelector("[data-scroll-to-top]");
    const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
    // Leave the header in document flow; translating it never shifts page content.
    let lastY = Math.max(0, window.scrollY),
      direction = 0,
      distance = 0,
      scheduled = false;
    const showHeader = () => header.classList.remove("is-scroll-hidden");
    const resetDirection = () => {
      lastY = Math.max(0, window.scrollY);
      direction = 0;
      distance = 0;
    };
    const updateHeader = () => {
      scheduled = false;
      const maximum = Math.max(
        0,
        document.documentElement.scrollHeight - innerHeight,
      );
      const y = Math.max(0, Math.min(window.scrollY, maximum));
      const ratio = maximum ? y / maximum : 0;
      const value = String(maximum && y >= maximum - 1 ? 100 : Math.floor(ratio * 100));
      progress.hidden = maximum === 0;
      progress.style.setProperty("--page-scroll-ratio", ratio);
      if (progress.getAttribute("aria-valuenow") !== value) {
        progress.setAttribute("aria-valuenow", value);
        percent.textContent = `${value}%`;
      }
      scrollToTop.classList.toggle("is-visible", y >= Math.max(500, innerHeight * .8));
      const delta = y - lastY;
      lastY = y;
      const stripHeight =
        document.querySelector(".university-strip")?.offsetHeight || 0;
      header.classList.toggle("is-scrolled", y > stripHeight);
      if (
        y <= header.offsetHeight + stripHeight ||
        headerMenus.some((menu) => menu.open) ||
        header.querySelector(":focus-visible")
      ) {
        showHeader();
        direction = 0;
        distance = 0;
        return;
      }
      if (!delta) return;
      const nextDirection = Math.sign(delta);
      distance =
        nextDirection === direction
          ? distance + Math.abs(delta)
          : Math.abs(delta);
      direction = nextDirection;
      if (direction < 0 && distance >= 8) showHeader();
      if (direction > 0 && distance >= 18)
        header.classList.add("is-scroll-hidden");
    };
    const scheduleUpdate = () => {
      if (!scheduled) {
        scheduled = true;
        requestAnimationFrame(updateHeader);
      }
    };
    window.addEventListener("scroll", scheduleUpdate, { passive: true });
    new ResizeObserver(scheduleUpdate).observe(document.body);
    scrollToTop.addEventListener("click", () => {
      header.querySelector(".brand").focus({ preventScroll: true });
      const instant = reducedMotion.matches || document.body.classList.contains("reduce-motion");
      window.scrollTo({ top: 0, behavior: instant ? "instant" : "smooth" });
    });
    header.addEventListener("focusin", () => {
      showHeader();
      resetDirection();
    });
    for (const menu of headerMenus) {
      menu.addEventListener("toggle", () => {
        if (menu.open) {
          showHeader();
          resetDirection();
        }
      });
    }
    window.addEventListener("resize", () => {
      showHeader();
      resetDirection();
      updateHeader();
    });
    window.addEventListener("pageshow", () => {
      showHeader();
      resetDirection();
      scheduleUpdate();
    });
    updateHeader();
  }
})();
