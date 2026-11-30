(() => {
  const checklist = document.querySelector("[data-ad-progress]");
  const form = document.querySelector("#listing-form");
  if (!checklist || !form) return;

  const details = checklist.querySelector("details");
  const count = checklist.querySelector("[data-ad-progress-count]");
  const bar = checklist.querySelector("progress");
  const steps = [...checklist.querySelectorAll("[data-ad-step]")];
  const required = steps.filter((step) => !step.hasAttribute("data-ad-optional"));
  const photoCount = form.querySelector("[data-photo-count]");
  const narrow = matchMedia("(max-width: 900px)");

  function filled(name) {
    if (name === "photos") return Number(photoCount.dataset.photoCount) > 0;
    const field = form.elements.namedItem(name);
    if (field.disabled || field.closest(".form-field")?.hidden) return true;
    return Boolean(field.value.trim()) && field.validity.valid && field.getAttribute("aria-invalid") !== "true";
  }

  function update() {
    let done = 0;
    for (const step of steps) {
      const complete = step.dataset.adStep.split(" ").every(filled);
      step.classList.toggle("is-complete", complete);
      step.querySelector("[data-ad-step-status]").textContent = complete ? ", заполнено" : ", не заполнено";
      if (complete && !step.hasAttribute("data-ad-optional")) done++;
    }
    bar.value = done;
    const label = `${done} из ${required.length}`;
    if (count.textContent !== label) count.textContent = label;
  }

  checklist.addEventListener("click", (event) => {
    const link = event.target.closest("a");
    if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const names = link.closest("[data-ad-step]").dataset.adStep.split(" ");
    const name = names.find((field) => !filled(field)) ?? names[0];
    let target = document.getElementById(`ad-field-${name}`);
    if (target.hidden && name === "price_type") target = document.getElementById("ad-field-kind");
    event.preventDefault();
    if (narrow.matches) details.open = false;
    target.scrollIntoView({ block: "start" });
    const control = target.querySelector('.custom-select-trigger, [aria-checked="true"][role="radio"]')
      ?? target.querySelector("input:not([type=hidden]), textarea, select");
    control?.focus({ preventScroll: true });
  });

  function onEdit(event) {
    if (event.target.name) event.target.removeAttribute("aria-invalid");
    update();
  }

  form.addEventListener("input", onEdit);
  form.addEventListener("change", onEdit);
  new MutationObserver(update).observe(form, {
    attributes: true,
    subtree: true,
    attributeFilter: ["data-photo-count", "aria-invalid"],
  });
  const fit = () => { details.open = !narrow.matches; };
  narrow.addEventListener("change", fit);
  bar.max = required.length;
  fit();
  update();
  checklist.hidden = false;
})();
