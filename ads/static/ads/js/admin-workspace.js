(() => {
  if (document.querySelector("#changelist .admin-quick-filters")) {
    for (const filter of document.querySelectorAll("#changelist-filter details")) {
      filter.open = Boolean(filter.querySelector("li.selected:not(:first-child)"));
    }
  }

  const nav = document.querySelector("[data-admin-sections]");
  if (!nav) return;
  const media = matchMedia("(min-width:1100px)");
  const update = () => {
    nav.open = media.matches;
  };
  update();
  media.addEventListener("change", update);
})();
