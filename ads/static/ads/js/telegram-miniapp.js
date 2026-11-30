(() => {
  const sdk = document.getElementById("telegram-web-app-sdk");
  const gate = document.querySelector("[data-telegram-gate]");
  const status = document.querySelector("[data-telegram-status]");
  const retry = document.querySelector("[data-telegram-retry]");
  const sdkTimeout = window.setTimeout(showConnectionHelp, 8000);

  function showConnectionHelp() {
    window.clearTimeout(sdkTimeout);
    if (gate) status.textContent = "Telegram не загрузил вход. Можно открыть каталог или перезапустить приложение из чата с ботом.";
  }

  function start() {
    window.clearTimeout(sdkTimeout);
    const app = window.Telegram?.WebApp;
    if (!app) {
      showConnectionHelp();
      return;
    }

    if (gate) {
      if (app.initData) {
        retry.addEventListener("click", () => signIn(app.initData));
        signIn(app.initData);
      } else {
        status.textContent = "Откройте приложение кнопкой «Открыть Доску» в Telegram-боте.";
      }
    }

    configureTelegram(app);
  }

  if (window.Telegram?.WebApp) {
    start();
  } else {
    sdk.addEventListener("load", start, { once: true });
    sdk.addEventListener("error", showConnectionHelp, { once: true });
  }

  function configureTelegram(app) {
    function resize() {
      const insets = app.contentSafeAreaInset;
      const root = document.documentElement;
      root.style.setProperty("--telegram-safe-top", `${insets?.top || 0}px`);
      root.style.setProperty("--telegram-safe-bottom", `${insets?.bottom || 0}px`);
    }

    app.ready?.();
    app.expand?.();
    if (app.isVersionAtLeast?.("6.1")) {
      app.setHeaderColor?.("#ffffff");
      app.setBackgroundColor?.("#f7f8fb");
      if (location.pathname === "/" || location.pathname === "/telegram/") {
        app.BackButton?.hide?.();
      } else {
        app.BackButton?.show?.();
        app.BackButton?.onClick?.(() => {
          if (document.referrer.startsWith(location.origin + "/")) history.back();
          else location.assign("/");
        });
      }
    }
    resize();
    app.onEvent?.("contentSafeAreaChanged", resize);
    app.onEvent?.("safeAreaChanged", resize);

    document.querySelectorAll("[data-telegram-link]").forEach((link) => {
      link.addEventListener("click", (event) => {
        if (!app.initData || typeof app.openTelegramLink !== "function") return;
        event.preventDefault();
        app.openTelegramLink(link.href);
      });
    });

    const subscriptions = document.querySelector("[data-telegram-subscriptions]");
    if (subscriptions && app.initData && app.isVersionAtLeast?.("6.9") && typeof app.requestWriteAccess === "function") {
      subscriptions.addEventListener("submit", (event) => {
        if (subscriptions.dataset.botCanWrite === "1" || !subscriptions.querySelector('input[type="checkbox"]:checked')) return;
        event.preventDefault();
        app.requestWriteAccess((granted) => {
          if (!granted) {
            subscriptions.querySelector("[data-telegram-subscription-status]").textContent = "Подписки выключены. Чтобы их включить, разрешите сообщения от бота.";
            return;
          }
          subscriptions.elements.write_granted.value = "1";
          subscriptions.submit();
        });
      });
    }
  }

  async function signIn(initData) {
    retry.hidden = true;
    status.textContent = "Подключаем ваш аккаунт…";
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch(gate.dataset.telegramGate, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": gate.querySelector('[name="csrfmiddlewaretoken"]').value,
        },
        body: JSON.stringify({ init_data: initData }),
        signal: controller.signal,
      });
      if (response.status === 403 && !response.headers.get("Content-Type")?.includes("application/json")) {
        status.textContent = "Не удалось сохранить вход. Попробуйте открыть Доску в приложении Telegram на телефоне или компьютере.";
        return;
      }
      const result = await response.json();
      if (!response.ok) {
        status.textContent = result.detail || "Не удалось войти. Откройте приложение ещё раз.";
        retry.hidden = response.status !== 429 && response.status < 500;
        return;
      }
      const destinations = ["/", "/telegram/connect/", "/settings/", "/messages/", "/notifications/", "/help/"];
      if (!destinations.includes(result.url)) throw new Error("Unexpected sign-in destination");
      location.replace(result.url);
    } catch {
      status.textContent = "Доска не ответила на запрос входа. Попробуйте ещё раз или откройте каталог.";
      retry.hidden = false;
    } finally {
      window.clearTimeout(timeout);
    }
  }
})();
