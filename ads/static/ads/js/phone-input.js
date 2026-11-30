function formatPhoneInput(input) {
  const raw = input.value;
  if (!/^\s*\+?[0-9\s().–-]*$/.test(raw)) return;
  const originalDigits = raw.replace(/[^0-9]/g, "");
  if (!originalDigits) return;

  let digits = originalDigits;
  if (!raw.trimStart().startsWith("+")) {
    if (digits.startsWith("00")) digits = digits.slice(2);
    else if (digits.length === 10 || (digits.length < 10 && !/^[78]/.test(digits))) digits = "7" + digits;
    else if (digits.startsWith("8") && digits.length <= 11) digits = "7" + digits.slice(1);
  }

  let formatted = `+${digits}`;
  if (digits.startsWith("7")) {
    const city = digits.slice(1, 4);
    const number = digits.slice(4);
    formatted = "+7";
    if (city) formatted += ` (${city}${city.length === 3 ? ")" : ""}`;
    if (number) formatted += ` ${number.slice(0, 3)}`;
    if (number.length > 3) formatted += `-${number.slice(3, 5)}`;
    if (number.length > 5) formatted += `-${number.slice(5)}`;
  }
  if (formatted === raw) return;

  const previous = raw.slice(0, input.selectionStart ?? raw.length).replace(/[^0-9]/g, "").length;
  const digitPosition = Math.max(0, previous + digits.length - originalDigits.length);
  let caret = 1;
  if ((input.selectionStart ?? raw.length) === raw.length) {
    caret = formatted.length;
  } else {
    let seen = 0;
    while (caret < formatted.length && seen < digitPosition) {
      if (/[0-9]/.test(formatted[caret])) seen++;
      caret++;
    }
  }
  input.value = formatted;
  input.setSelectionRange(caret, caret);
}

document.querySelectorAll("[data-phone-input]").forEach((input) => {
  input.addEventListener("input", (event) => {
    if (!event.isComposing) formatPhoneInput(input);
  });
  input.addEventListener("compositionend", () => formatPhoneInput(input));
});
