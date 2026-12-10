/* Shared behaviour for the three 2026 prototypes. Visuals live in each HTML file. */
(function () {
  const LIMITS = { apps: 8, running: 4, images: 10 };

  function esc(value) {
    return String(value).replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    })[ch]);
  }

  function bytes(value) {
    return new Intl.NumberFormat("ru-RU").format(value);
  }

  function tone(status) {
    if (status === "ready" || status === "running") return "go";
    if (status === "rejected" || status === "failed") return "stop";
    if (status === "stopped" || status === "exited") return "idle";
    return "wait";
  }

  function statusText(item) {
    if (item.status === "uploading") return `uploading ${item.pct}%`;
    return item.status;
  }

  function quota(state) {
    const running = state.apps.filter((app) => app.runtime_status === "running").length;
    return [
      ["Приложения", `использовано ${state.apps.length}/${LIMITS.apps}`],
      ["Запущенные", `использовано ${running}/${LIMITS.running}`],
      ["Миллиядра CPU", "использовано 1500/4000"],
      ["Память", "использовано 512 МБ/2048 МБ"],
      ["Диск", "использовано 1200 МБ/10240 МБ"],
      ["Образы", `использовано ${state.images.length}/${LIMITS.images}`],
      ["Объём образов", "использовано 890 МБ/5120 МБ"],
      ["Миллиядра CPU", "предел 1000"],
      ["Память на приложение", "предел 512 МБ"],
    ];
  }

  function lead(state) {
    const rows = quota(state);
    return `${rows[0][0]}: ${rows[0][1]}. ${rows[1][0]}: ${rows[1][1]}.`;
  }

  function readyImages(state) {
    return state.images.filter((image) => image.status === "ready");
  }

  function logText(app) {
    const stamp = (min, sec) => `2026-12-08T09:${String(min).padStart(2, "0")}:${String(sec).padStart(2, "0")}Z`;
    if (app.runtime_status === "pending" || app.runtime_status === "starting") {
      return [
        `${stamp(40, 1)} stderr: preparing ${app.slug}`,
        `${stamp(40, 2)} stdout: waiting for the runtime`,
      ].join("\n");
    }
    const lines = [
      [40, 2, `stderr: starting ${app.slug}`],
      [40, 3, "config loaded from /data/config"],
      [40, 3, "data directory /data is writable"],
      [40, 4, `listening on 0.0.0.0:${app.container_port}`],
      [40, 4, "stdout: ready for requests"],
      [41, 10, "GET /health 200 1ms"],
      [41, 40, "GET /health 200 1ms"],
      [42, 11, "GET / 200 4ms"],
      [43, 0, "stdout: checkpoint written to /data/state"],
      [44, 12, "GET /health 200 1ms"],
      [45, 5, "stderr: slow query 180ms on /data/index"],
      [45, 6, "stdout: query retried, 200"],
      [46, 20, "GET /health 200 1ms"],
      [47, 2, "PUT /data/record 201 12ms"],
      [48, 14, "GET /health 200 1ms"],
      [49, 33, "stdout: compaction finished, 128 records"],
      [50, 1, "GET /health 200 1ms"],
      [51, 18, "GET /health 200 2ms"],
      [52, 7, "stderr: client closed connection early"],
      [52, 40, "GET /health 200 1ms"],
      [53, 11, "GET /ready 200 1ms"],
      [54, 0, "stdout: backup copied to /data/backup"],
      [55, 22, "GET /health 200 1ms"],
    ];
    if (app.runtime_status === "failed") {
      lines.push([56, 1, `stderr: lock file present in ${app.data_path}`]);
      lines.push([56, 2, "stderr: process exited with status 1"]);
    } else if (app.runtime_status === "stopping") {
      lines.push([56, 1, "stdout: stop requested"]);
    } else if (app.runtime_status === "exited" || app.runtime_status === "stopped") {
      lines.push([56, 1, "stdout: stop requested"]);
      lines.push([56, 2, "stderr: listeners closed, exit 0"]);
    } else {
      lines.push([56, 8, "GET /health 200 1ms"]);
      lines.push([57, 0, "stdout: tail held at 200 lines"]);
    }
    return lines.map(([min, sec, msg]) => `${stamp(min, sec)} ${msg}`).join("\n");
  }

  function initialState() {
    return {
      authed: false,
      loginUser: "",
      loginPass: "",
      loginError: "",
      pending: "",
      screen: "apps",
      appId: "app_ledger",
      quotaOpen: false,
      openId: "",
      confirm: null,
      notice: "",
      noticeWhere: "",
      draft: {
        imageId: "img_ledger",
        slug: "",
        port: "8080",
        path: "/data",
        env: [{ name: "", value: "" }],
        replaceId: "img_ledger",
      },
      images: [
        { id: "img_ledger", filename: "ledger-1.4.tar", size_bytes: 505872384, status: "ready", pct: 100, error_message: "" },
        { id: "img_notes", filename: "notes.tar", size_bytes: 128450560, status: "validating", pct: 100, error_message: "" },
        { id: "img_arm", filename: "registry-arm.tar", size_bytes: 73400320, status: "rejected", pct: 100, error_message: "Архитектура образа не поддерживается" },
      ],
      apps: [
        {
          id: "app_ledger",
          slug: "ledger",
          desired_state: "running",
          runtime_status: "running",
          url: "https://ledger.polygon.example",
          container_port: 8080,
          data_path: "/data",
          image_id: "img_ledger",
          env: [{ name: "LOG_LEVEL", value: "info" }],
        },
        {
          id: "app_notes",
          slug: "notes",
          desired_state: "stopped",
          runtime_status: "exited",
          url: "https://notes.polygon.example",
          container_port: 3000,
          data_path: "/data",
          image_id: "img_ledger",
          env: [{ name: "PORT", value: "3000" }],
        },
        {
          id: "app_registry",
          slug: "registry",
          desired_state: "running",
          runtime_status: "failed",
          url: "https://registry.polygon.example",
          container_port: 5000,
          data_path: "/var/lib/registry",
          image_id: "img_ledger",
          env: [],
        },
      ],
    };
  }

  function mount(root, render) {
    const state = initialState();
    let signature = "";
    let runtimeTimer = 0;
    let uploadTimer = 0;
    let bootTimer = 0;
    let loginTimer = 0;

    function appById(id) {
      return state.apps.find((app) => app.id === id) || null;
    }

    function imageById(id) {
      return state.images.find((image) => image.id === id) || null;
    }

    function paint() {
      const next = `${state.authed}|${state.screen}`;
      const jump = next !== signature;
      const y = window.scrollY;
      root.innerHTML = render(state);
      if (jump) {
        const opened = root.querySelector('[data-act="open"][aria-expanded="true"]');
        if (opened) opened.scrollIntoView({ block: "start" });
        else window.scrollTo(0, 0);
      } else {
        window.scrollTo(0, y);
      }
      signature = next;
    }

    function fail(where, message) {
      state.notice = message;
      state.noticeWhere = where;
      state.confirm = null;
      paint();
    }

    function lifecycle(mode) {
      const app = appById(state.appId);
      if (!app) return;
      window.clearTimeout(runtimeTimer);
      state.notice = "";
      if (mode === "start" || mode === "restart") {
        app.desired_state = "running";
        app.runtime_status = "starting";
        state.pending = mode;
        paint();
        runtimeTimer = window.setTimeout(() => {
          if (app.runtime_status === "starting") app.runtime_status = "running";
          state.pending = "";
          paint();
        }, 700);
        return;
      }
      app.desired_state = "stopped";
      app.runtime_status = "stopping";
      state.pending = "stop";
      paint();
      runtimeTimer = window.setTimeout(() => {
        if (app.runtime_status === "stopping") app.runtime_status = "exited";
        state.pending = "";
        paint();
      }, 700);
    }

    function startUpload(name, size) {
      if (state.images.some((image) => image.status === "uploading")) return;
      if (state.images.length >= LIMITS.images) {
        fail("images", "Превышена квота");
        return;
      }
      const item = {
        id: `img_${Math.random().toString(36).slice(2, 7)}`,
        filename: name,
        size_bytes: size || 18874368,
        status: "uploading",
        pct: 0,
        error_message: "",
      };
      state.images.unshift(item);
      state.notice = "";
      paint();
      window.clearInterval(uploadTimer);
      uploadTimer = window.setInterval(() => {
        if (item.status !== "uploading") {
          window.clearInterval(uploadTimer);
          return;
        }
        item.pct = Math.min(100, item.pct + 9);
        if (item.pct < 100) {
          const node = root.querySelector(`[data-live="img-${item.id}"]`);
          if (node) node.textContent = statusText(item);
          else paint();
          return;
        }
        window.clearInterval(uploadTimer);
        item.status = "validating";
        paint();
        window.setTimeout(() => {
          if (item.status !== "validating") return;
          item.status = "publishing";
          paint();
          window.setTimeout(() => {
            if (item.status === "publishing") item.status = "ready";
            paint();
          }, 600);
        }, 600);
      }, 140);
    }

    function syncDraft() {
      root.querySelectorAll("[data-draft]").forEach((el) => {
        state.draft[el.getAttribute("data-draft")] = el.value;
      });
      root.querySelectorAll("[data-env]").forEach((el) => {
        const row = state.draft.env[Number(el.getAttribute("data-env"))];
        if (row) row[el.getAttribute("data-env-key")] = el.value;
      });
      const replace = root.querySelector("[data-replace]");
      if (replace) state.draft.replaceId = replace.value;
    }

    function createApp() {
      syncDraft();
      const slug = state.draft.slug.trim();
      const port = Number(state.draft.port);
      const path = state.draft.path.trim() || "/data";
      const image = imageById(state.draft.imageId);
      if (!image || image.status !== "ready") {
        fail("apps", "Образ ещё не готов");
        return;
      }
      if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(slug)) {
        fail("apps", "Имя страницы может содержать только строчные латинские буквы, цифры и дефис.");
        return;
      }
      if (state.apps.some((app) => app.slug === slug)) {
        fail("apps", "Имя страницы уже занято");
        return;
      }
      if (!Number.isInteger(port) || port < 1 || port > 65535) {
        fail("apps", "Порт должен быть числом от 1 до 65535.");
        return;
      }
      if (!path.startsWith("/")) {
        fail("apps", "Путь должен начинаться с /.");
        return;
      }
      if (state.apps.length >= LIMITS.apps) {
        fail("apps", "Превышена квота");
        return;
      }
      const id = `app_${Date.now().toString(36)}`;
      state.apps.push({
        id,
        slug,
        desired_state: "stopped",
        runtime_status: "pending",
        url: `https://${slug}.polygon.example`,
        container_port: port,
        data_path: path,
        image_id: image.id,
        env: state.draft.env.filter((pair) => pair.name.trim()).map((pair) => ({ name: pair.name.trim(), value: pair.value })),
      });
      state.draft.slug = "";
      state.draft.env = [{ name: "", value: "" }];
      state.notice = "";
      state.screen = "app";
      state.appId = id;
      state.openId = id;
      state.confirm = null;
      paint();
    }

    function replaceImage() {
      syncDraft();
      const app = appById(state.appId);
      const image = imageById(state.draft.replaceId || state.draft.imageId);
      if (!app) return;
      if (!image || image.status !== "ready") {
        fail("app", "Образ ещё не готов");
        return;
      }
      app.image_id = image.id;
      state.notice = "";
      paint();
    }

    function act(name, id) {
      if (name === "goto") {
        state.notice = "";
        state.confirm = null;
        if (id.startsWith("app:")) {
          state.screen = "app";
          state.appId = id.slice(4);
          state.openId = state.appId;
        } else {
          state.screen = id;
        }
        paint();
        return;
      }
      if (name === "logout") {
        window.clearTimeout(loginTimer);
        state.authed = false;
        state.loginPass = "";
        state.loginError = "";
        state.pending = "";
        state.screen = "apps";
        paint();
        return;
      }
      if (name === "quota") {
        state.quotaOpen = !state.quotaOpen;
        paint();
        return;
      }
      if (name === "open") {
        state.openId = state.openId === id ? "" : id;
        if (id.startsWith("app_") && state.openId) state.appId = id;
        state.confirm = null;
        paint();
        return;
      }
      if (name === "login") {
        syncLogin();
        const pass = state.loginPass.trim();
        const user = state.loginUser.trim();
        if (!user || !pass) return;
        state.pending = "login";
        state.loginError = "";
        paint();
        window.clearTimeout(loginTimer);
        loginTimer = window.setTimeout(() => {
          state.pending = "";
          if (pass === "polygon") {
            state.authed = true;
            state.loginError = "";
            state.loginPass = "";
            state.screen = "apps";
          } else if (pass === "access") {
            state.loginError = "Нет доступа к платформе";
            state.loginPass = "";
          } else if (pass === "ldap") {
            state.loginError = "Служба каталога недоступна";
            state.loginPass = "";
          } else if (pass === "offline") {
            state.loginError = "Нет ответа от сервера";
            state.loginPass = "";
          } else {
            state.loginError = "Неверное имя или пароль";
            state.loginPass = "";
          }
          paint();
        }, 180);
        return;
      }
      if (name === "create") {
        createApp();
        return;
      }
      if (name === "replace") {
        replaceImage();
        return;
      }
      if (name === "env-add") {
        syncDraft();
        if (state.draft.env.length < 4) state.draft.env.push({ name: "", value: "" });
        paint();
        return;
      }
      if (name === "env-remove") {
        syncDraft();
        if (state.draft.env.length > 1) state.draft.env.splice(Number(id), 1);
        paint();
        return;
      }
      if (name === "start" || name === "restart" || name === "stop") {
        lifecycle(name);
        return;
      }
      if (name === "delete-ask") {
        state.confirm = { type: "app" };
        paint();
        return;
      }
      if (name === "image-ask") {
        state.confirm = { type: "image", id };
        paint();
        return;
      }
      if (name === "cancel") {
        state.confirm = null;
        paint();
        return;
      }
      if (name === "delete-yes") {
        state.apps = state.apps.filter((app) => app.id !== state.appId);
        state.confirm = null;
        state.screen = "apps";
        state.openId = "";
        paint();
        return;
      }
      if (name === "image-yes") {
        const imageId = state.confirm && state.confirm.id;
        if (state.apps.some((app) => app.image_id === imageId)) {
          fail("images", "Образ используется приложением");
          return;
        }
        state.images = state.images.filter((image) => image.id !== imageId);
        state.confirm = null;
        state.notice = "";
        paint();
      }
    }

    function syncLogin() {
      const user = root.querySelector('[data-login="user"]');
      const pass = root.querySelector('[data-login="pass"]');
      if (user) state.loginUser = user.value;
      if (pass) state.loginPass = pass.value;
    }

    root.addEventListener("click", (event) => {
      const el = event.target.closest("[data-act]");
      if (!el || !root.contains(el)) return;
      if (el.tagName === "A") event.preventDefault();
      act(el.getAttribute("data-act"), el.getAttribute("data-id") || "");
    });

    root.addEventListener("submit", (event) => {
      const form = event.target;
      if (!(form instanceof HTMLFormElement)) return;
      event.preventDefault();
      act(form.getAttribute("data-act") || "submit", "");
    });

    root.addEventListener("input", (event) => {
      const el = event.target;
      if (!(el instanceof HTMLElement)) return;
      if (el.hasAttribute("data-login")) {
        state[el.getAttribute("data-login") === "user" ? "loginUser" : "loginPass"] = el.value;
      }
      const draftKey = el.getAttribute("data-draft");
      if (draftKey) state.draft[draftKey] = el.value;
      if (el.hasAttribute("data-env")) {
        const row = state.draft.env[Number(el.getAttribute("data-env"))];
        if (row) row[el.getAttribute("data-env-key")] = el.value;
      }
    });

    root.addEventListener("change", (event) => {
      const el = event.target;
      if (!(el instanceof HTMLInputElement || el instanceof HTMLSelectElement)) return;
      if (el.getAttribute("data-act") === "upload" && el instanceof HTMLInputElement && el.files && el.files[0]) {
        const file = el.files[0];
        startUpload(file.name, file.size);
        return;
      }
      const draftKey = el.getAttribute("data-draft");
      if (draftKey) state.draft[draftKey] = el.value;
      if (el.hasAttribute("data-replace")) state.draft.replaceId = el.value;
    });

    document.addEventListener("keydown", (event) => {
      if (window.parent === window) return;
      const tag = event.target instanceof HTMLElement ? event.target.tagName : "";
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(tag) || (event.target instanceof HTMLElement && event.target.isContentEditable)) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      window.parent.postMessage({ protoKey: event.key }, "*");
    });

    paint();

    bootTimer = window.setTimeout(() => {
      const notes = imageById("img_notes");
      if (!notes || notes.status !== "validating") return;
      notes.status = "publishing";
      paint();
      bootTimer = window.setTimeout(() => {
        if (notes.status === "publishing") notes.status = "ready";
        paint();
      }, 800);
    }, 1000);
  }

  window.DumpKit = { mount, esc, bytes, tone, quota, lead, readyImages, logText, statusText };
})();
