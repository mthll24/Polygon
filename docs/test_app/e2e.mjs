/**
 * Сборка образа, проверка приложения и размещение через API платформы.
 *
 * Локальная проверка выполняется всегда.
 * Размещение выполняется, когда заданы PLATFORM_BASE и PLATFORM_SESSION:
 * сессия владельца с is_user=true, cookie platform_session.
 */

import { spawn } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const TAG = "dump-test-rows:local";
const CONTAINER = "dump-test-rows-smoke";
const VOLUME = "dump-test-rows-data";
const LOCAL_PORT = 18080;
const APP_PORT = 8080;
const CHUNK = 8 * 1024 * 1024;

function run(args, timeoutMs = 180000) {
  return new Promise((resolve, reject) => {
    const child = spawn("docker", args, { cwd: ROOT, windowsHide: true });
    let stdout = "";
    let stderr = "";
    const timer = setTimeout(() => {
      child.kill();
      reject(new Error(`timeout: docker ${args.join(" ")}`));
    }, timeoutMs);
    child.stdout.on("data", (chunk) => {
      stdout += chunk.toString();
    });
    child.stderr.on("data", (chunk) => {
      stderr += chunk.toString();
    });
    child.on("error", (error) => {
      clearTimeout(timer);
      reject(error);
    });
    child.on("close", (code) => {
      clearTimeout(timer);
      if (code !== 0) {
        reject(new Error(`command failed: docker ${args.join(" ")}\n${stdout}\n${stderr}`));
        return;
      }
      resolve(stdout);
    });
  });
}

function runAllowFail(args) {
  return new Promise((resolve) => {
    const child = spawn("docker", args, { cwd: ROOT, windowsHide: true });
    child.on("error", () => resolve());
    child.on("close", () => resolve());
  });
}

function httpCall({ host, port, method, path: requestPath, headers = {}, body = null, timeout = 20000 }) {
  const requestHeaders = { ...headers };
  if (body && requestHeaders["Content-Length"] == null && requestHeaders["content-length"] == null) {
    requestHeaders["Content-Length"] = String(body.length);
  }
  return new Promise((resolve, reject) => {
    const request = http.request(
      { host, port, method, path: requestPath, headers: requestHeaders, timeout },
      (response) => {
        const chunks = [];
        response.on("data", (chunk) => chunks.push(chunk));
        response.on("end", () => {
          const found = {};
          for (let index = 0; index < response.rawHeaders.length; index += 2) {
            found[response.rawHeaders[index].toLowerCase()] = response.rawHeaders[index + 1];
          }
          resolve({
            status: response.statusCode ?? 0,
            headers: found,
            body: Buffer.concat(chunks),
          });
        });
      },
    );
    request.on("error", reject);
    request.on("timeout", () => request.destroy(new Error("timeout")));
    if (body) {
      request.write(body);
    }
    request.end();
  });
}

function form(data) {
  return Buffer.from(new URLSearchParams(data).toString());
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function assertListen() {
  const stdout = await run(["exec", CONTAINER, "cat", "/proc/net/tcp"]);
  const listening = stdout.split(/\r?\n/).some((line) => {
    const parts = line.trim().split(/\s+/);
    if (parts.length < 4 || parts[3] !== "0A") {
      return false;
    }
    const [address, portHex] = parts[1].split(":");
    return address === "00000000" && Number.parseInt(portHex, 16) === APP_PORT;
  });
  if (!listening) {
    throw new Error(`process is not listening on 0.0.0.0:${APP_PORT}\n${stdout}`);
  }
}

async function waitHome(host, port, headers) {
  const deadline = Date.now() + 20000;
  let lastStatus = 0;
  let lastBody = Buffer.from("");
  while (Date.now() < deadline) {
    try {
      const response = await httpCall({ host, port, method: "GET", path: "/", headers });
      lastStatus = response.status;
      lastBody = response.body;
      if (
        response.status === 200
        && response.body.includes("Новая таблица")
        && response.body.includes("sqlite:////data/rows.sqlite")
      ) {
        return;
      }
    } catch {
      // Маршрут nginx появляется после reload.
    }
    await sleep(400);
  }
  throw new Error(`home failed: ${lastStatus} ${lastBody.subarray(0, 300).toString("utf8")}`);
}

async function waitTables(host, port, headers) {
  const deadline = Date.now() + 20000;
  let lastStatus = 0;
  let lastBody = Buffer.from("");
  while (Date.now() < deadline) {
    try {
      const response = await httpCall({ host, port, method: "GET", path: "/api/tables", headers });
      lastStatus = response.status;
      lastBody = response.body;
      if (response.status === 200) {
        return response.body;
      }
    } catch {
      // Маршрут nginx появляется после reload.
    }
    await sleep(400);
  }
  throw new Error(`data missing after stop: ${lastStatus} ${lastBody.subarray(0, 300).toString("utf8")}`);
}

async function exercise(host, port, headers) {
  await waitHome(host, port, headers);

  const created = await httpCall({
    host,
    port,
    method: "POST",
    path: "/tables",
    headers: { ...headers, "Content-Type": "application/x-www-form-urlencoded" },
    body: form({ name: "notes", columns: "title, body" }),
  });
  if (created.status !== 303 || created.headers.location !== "/") {
    throw new Error(
      `create table failed: ${created.status} ${created.headers.location} ${created.body.subarray(0, 400).toString("utf8")}`,
    );
  }

  const rejected = await httpCall({
    host,
    port,
    method: "POST",
    path: "/tables",
    headers: { ...headers, "Content-Type": "application/x-www-form-urlencoded" },
    body: form({ name: "bad name", columns: "title" }),
  });
  if (rejected.status !== 400) {
    throw new Error(`bad table name was accepted: ${rejected.status}`);
  }

  async function add(title, text) {
    const inserted = await httpCall({
      host,
      port,
      method: "POST",
      path: "/t/notes",
      headers: { ...headers, "Content-Type": "application/x-www-form-urlencoded" },
      body: form({ title, body: text }),
    });
    if (inserted.status !== 303 || inserted.headers.location !== "/t/notes") {
      throw new Error(`insert failed: ${inserted.status} ${inserted.headers.location} ${inserted.body.subarray(0, 300).toString()}`);
    }
  }

  await add("первая", "строка-1");
  await add("вторая", "строка-2");

  const api = await httpCall({ host, port, method: "GET", path: "/api/tables", headers });
  if (api.status !== 200) {
    throw new Error(`api failed: ${api.status}`);
  }
  const payload = JSON.parse(api.body.toString("utf8"));
  const notes = payload.tables.find((item) => item.name === "notes");
  if (!notes) {
    throw new Error("notes table missing");
  }
  if (JSON.stringify(notes.columns) !== JSON.stringify(["title", "body"])) {
    throw new Error(`columns mismatch: ${notes.columns.join(",")}`);
  }
  const titles = notes.rows.map((row) => row.title);
  const bodies = notes.rows.map((row) => row.body);
  if (JSON.stringify(titles) !== JSON.stringify(["первая", "вторая"])) {
    throw new Error(`rows mismatch: ${JSON.stringify(titles)}`);
  }
  if (JSON.stringify(bodies) !== JSON.stringify(["строка-1", "строка-2"])) {
    throw new Error(`values mismatch: ${JSON.stringify(bodies)}`);
  }
  if (payload.tables.some((item) => item.name === "bad name")) {
    throw new Error("invalid table was stored");
  }

  const described = await httpCall({ host, port, method: "GET", path: "/api/database", headers });
  if (described.status !== 200) {
    throw new Error(`database document failed: ${described.status}`);
  }
  const database = JSON.parse(described.body.toString("utf8"));
  if (database.engine !== "sqlite" || database.download_path !== "/database.sqlite") {
    throw new Error(`database document mismatch: ${described.body.toString("utf8")}`);
  }
  const file = await httpCall({ host, port, method: "GET", path: database.download_path, headers });
  if (file.status !== 200 || !file.body.includes("строка-1")) {
    throw new Error(`sqlite download missing the written row: ${file.status} ${file.body.length}`);
  }
}

async function localCheck() {
  await runAllowFail(["rm", "-f", CONTAINER]);
  await runAllowFail(["volume", "rm", "-f", VOLUME]);
  await run(["volume", "create", VOLUME], 30000);
  try {
    await run(
      ["run", "-d", "--name", CONTAINER, "-p", `127.0.0.1:${LOCAL_PORT}:${APP_PORT}`, "-v", `${VOLUME}:/data`, TAG],
      60000,
    );
    const deadline = Date.now() + 30000;
    let last = Buffer.from("");
    let healthy = false;
    while (Date.now() < deadline) {
      try {
        const response = await httpCall({ host: "127.0.0.1", port: LOCAL_PORT, method: "GET", path: "/health" });
        last = response.body;
        if (response.status === 200 && response.body.toString() === "ok\n") {
          healthy = true;
          break;
        }
      } catch {
        // Контейнер ещё поднимается.
      }
      await sleep(300);
    }
    if (!healthy) {
      const logText = await new Promise((resolve) => {
        const child = spawn("docker", ["logs", CONTAINER], { windowsHide: true });
        let stdout = "";
        let stderr = "";
        child.stdout.on("data", (chunk) => {
          stdout += chunk.toString();
        });
        child.stderr.on("data", (chunk) => {
          stderr += chunk.toString();
        });
        child.on("close", () => resolve(`${stdout}\n${stderr}`));
      });
      throw new Error(`health failed: ${last.toString()}\n${logText}`);
    }
    await assertListen();
    await exercise("127.0.0.1", LOCAL_PORT, { Host: "127.0.0.1" });
    await run(["restart", CONTAINER], 60000);
    const restartDeadline = Date.now() + 30000;
    while (Date.now() < restartDeadline) {
      try {
        const response = await httpCall({
          host: "127.0.0.1",
          port: LOCAL_PORT,
          method: "GET",
          path: "/api/tables",
        });
        if (response.status === 200) {
          const payload = JSON.parse(response.body.toString("utf8"));
          const titles = payload.tables
            .filter((item) => item.name === "notes")
            .flatMap((item) => item.rows.map((row) => row.title));
          if (JSON.stringify(titles) === JSON.stringify(["первая", "вторая"])) {
            return;
          }
        }
      } catch {
        // Порт после restart открывается не сразу.
      }
      await sleep(300);
    }
    throw new Error("rows did not survive container restart");
  } finally {
    await runAllowFail(["rm", "-f", CONTAINER]);
    await runAllowFail(["volume", "rm", "-f", VOLUME]);
  }
}

function platformRequest(base, method, requestPath, cookie, body, headers, timeout = 120000) {
  const url = new URL(base + requestPath);
  return httpCall({
    host: url.hostname,
    port: Number(url.port || 80),
    method,
    path: `${url.pathname}${url.search}`,
    headers: {
      Cookie: `platform_session=${cookie}`,
      "X-Requested-With": "platform",
      ...headers,
    },
    body,
    timeout,
  });
}

async function publish(base, cookie, archive) {
  const size = fs.statSync(archive).size;
  const created = await platformRequest(
    base,
    "POST",
    "/api/images",
    cookie,
    Buffer.from(JSON.stringify({ filename: "rows.tar", size_bytes: size })),
    { "Content-Type": "application/json" },
  );
  if (created.status !== 201) {
    throw new Error(`create image failed: ${created.status} ${created.body.toString("utf8")}`);
  }
  const image = JSON.parse(created.body.toString("utf8"));
  const imageId = String(image.id);
  if (!String(created.headers.location || "").includes(`/api/tus/${imageId}`)) {
    throw new Error(`tus location missing: ${created.headers.location}`);
  }
  const handle = await fs.promises.open(archive, "r");
  try {
    let offset = 0;
    while (offset < size) {
      const piece = Buffer.alloc(Math.min(CHUNK, size - offset));
      const { bytesRead } = await handle.read(piece, 0, piece.length, offset);
      const chunk = piece.subarray(0, bytesRead);
      const patched = await platformRequest(
        base,
        "PATCH",
        `/api/tus/${imageId}`,
        cookie,
        chunk,
        {
          "Upload-Offset": String(offset),
          "Tus-Resumable": "1.0.0",
          "Content-Type": "application/offset+octet-stream",
          "Content-Length": String(chunk.length),
        },
        300000,
      );
      if (patched.status !== 204) {
        throw new Error(`upload failed at ${offset}: ${patched.status} ${patched.body.toString("utf8")}`);
      }
      offset += chunk.length;
    }
  } finally {
    await handle.close();
  }
  const deadline = Date.now() + 300000;
  let last = "";
  while (Date.now() < deadline) {
    const response = await platformRequest(base, "GET", `/api/images/${imageId}`, cookie);
    if (response.status !== 200) {
      throw new Error(`image status failed: ${response.status} ${response.body.toString("utf8")}`);
    }
    const payload = JSON.parse(response.body.toString("utf8"));
    last = JSON.stringify(payload);
    if (payload.status === "ready") {
      return imageId;
    }
    if (payload.status === "rejected") {
      throw new Error(`image rejected: ${last}`);
    }
    await sleep(1000);
  }
  throw new Error(`image was not ready: ${last}`);
}

async function waitRuntime(base, cookie, appId, statusName, timeoutMs = 90000) {
  const deadline = Date.now() + timeoutMs;
  let last = {};
  while (Date.now() < deadline) {
    const response = await platformRequest(base, "GET", `/api/apps/${appId}`, cookie);
    if (response.status !== 200) {
      throw new Error(`app status failed: ${response.status} ${response.body.toString("utf8")}`);
    }
    last = JSON.parse(response.body.toString("utf8"));
    if (last.runtime_status === statusName) {
      return last;
    }
    if (last.runtime_status === "failed") {
      const logs = await platformRequest(base, "GET", `/api/apps/${appId}/logs?tail=200`, cookie);
      throw new Error(`app failed: ${JSON.stringify(last)}\n${logs.body.toString("utf8")}`);
    }
    await sleep(500);
  }
  throw new Error(`runtime did not become ${statusName}: ${JSON.stringify(last)}`);
}

async function platformCheck(archive) {
  const base = (process.env.PLATFORM_BASE || "").replace(/\/$/, "");
  const cookie = process.env.PLATFORM_SESSION || "";
  if (base === "" || cookie === "") {
    console.log("PLATFORM_SKIP no PLATFORM_BASE or PLATFORM_SESSION");
    return "";
  }
  const slug = process.env.PLATFORM_SLUG || "rows";
  const appsDomain = process.env.APPS_DOMAIN || "apps-corp.example";
  const nginxPort = Number(process.env.PLATFORM_HTTP_PORT || "8080");
  const imageId = await publish(base, cookie, archive);
  const created = await platformRequest(
    base,
    "POST",
    "/api/apps",
    cookie,
    Buffer.from(
      JSON.stringify({
        image_id: imageId,
        slug,
        container_port: APP_PORT,
        data_path: "/data",
        env: [],
      }),
    ),
    { "Content-Type": "application/json" },
  );
  if (created.status !== 201) {
    throw new Error(`create app failed: ${created.status} ${created.body.toString("utf8")}`);
  }
  const cardCreated = JSON.parse(created.body.toString("utf8"));
  const appId = String(cardCreated.id);
  if (cardCreated.runtime_status !== "pending") {
    throw new Error(`create started the container: ${JSON.stringify(cardCreated)}`);
  }
  const started = await platformRequest(base, "POST", `/api/apps/${appId}/start`, cookie);
  if (started.status !== 200) {
    throw new Error(`start failed: ${started.status} ${started.body.toString("utf8")}`);
  }
  const card = await waitRuntime(base, cookie, appId, "running");
  const scheme = process.env.TLS_MODE === "on" ? "https" : "http";
  const expected = `${scheme}://${slug}.${appsDomain}`;
  if (card.url !== expected) {
    throw new Error(`url mismatch: ${card.url} != ${expected}`);
  }
  const publicHeaders = { Host: `${slug}.${appsDomain}` };
  await exercise("127.0.0.1", nginxPort, publicHeaders);
  const stopped = await platformRequest(base, "POST", `/api/apps/${appId}/stop`, cookie);
  if (stopped.status !== 200) {
    throw new Error(`stop failed: ${stopped.status} ${stopped.body.toString("utf8")}`);
  }
  const stopDeadline = Date.now() + 40000;
  let sawStopped = false;
  while (Date.now() < stopDeadline) {
    try {
      const page = await httpCall({
        host: "127.0.0.1",
        port: nginxPort,
        method: "GET",
        path: "/",
        headers: publicHeaders,
      });
      if (page.status === 503 && page.body.includes("остановлено")) {
        sawStopped = true;
        break;
      }
    } catch {
      // nginx может на мгновение не ответить во время reload.
    }
    await sleep(400);
  }
  if (!sawStopped) {
    throw new Error("stopped page was not served");
  }
  const restarted = await platformRequest(base, "POST", `/api/apps/${appId}/start`, cookie);
  if (restarted.status !== 200) {
    throw new Error(`second start failed: ${restarted.status} ${restarted.body.toString("utf8")}`);
  }
  await waitRuntime(base, cookie, appId, "running");
  const raw = await waitTables("127.0.0.1", nginxPort, publicHeaders);
  const payload = JSON.parse(raw.toString("utf8"));
  const titles = payload.tables
    .filter((item) => item.name === "notes")
    .flatMap((item) => item.rows.map((row) => row.title));
  if (JSON.stringify(titles) !== JSON.stringify(["первая", "вторая"])) {
    throw new Error(`persisted rows mismatch: ${JSON.stringify(titles)}`);
  }
  console.log(`PLATFORM_OK url=${expected} app_id=${appId} image_id=${imageId}`);
  return expected;
}

async function main() {
  await run(["build", "--platform", "linux/amd64", "-t", TAG, "."], 600000);
  const architecture = (await run(["image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", TAG])).trim();
  if (architecture !== "linux/amd64") {
    throw new Error(`architecture is ${architecture}`);
  }
  await localCheck();
  console.log("LOCAL_OK");
  const dist = path.join(ROOT, "dist");
  fs.mkdirSync(dist, { recursive: true });
  const archive = path.join(dist, "image.tar");
  if (fs.existsSync(archive)) {
    fs.unlinkSync(archive);
  }
  await run(["save", "-o", archive, TAG], 300000);
  const url = await platformCheck(archive);
  if (url) {
    console.log(`OPEN ${url}`);
  }
}

async function resume(appId) {
  const base = (process.env.PLATFORM_BASE || "").replace(/\/$/, "");
  const cookie = process.env.PLATFORM_SESSION || "";
  const slug = process.env.PLATFORM_SLUG || "rows";
  const appsDomain = process.env.APPS_DOMAIN || "apps-corp.example";
  const nginxPort = Number(process.env.PLATFORM_HTTP_PORT || "8080");
  const started = await platformRequest(base, "POST", `/api/apps/${appId}/start`, cookie);
  if (started.status !== 200) {
    throw new Error(`start failed: ${started.status} ${started.body.toString("utf8")}`);
  }
  const card = await waitRuntime(base, cookie, appId, "running", 180000);
  const scheme = process.env.TLS_MODE === "on" ? "https" : "http";
  const expected = `${scheme}://${slug}.${appsDomain}`;
  if (card.url !== expected) {
    throw new Error(`url mismatch: ${card.url} != ${expected}`);
  }
  const publicHeaders = { Host: `${slug}.${appsDomain}` };
  await exercise("127.0.0.1", nginxPort, publicHeaders);
  const stopped = await platformRequest(base, "POST", `/api/apps/${appId}/stop`, cookie);
  if (stopped.status !== 200) {
    throw new Error(`stop failed: ${stopped.status} ${stopped.body.toString("utf8")}`);
  }
  const stopDeadline = Date.now() + 40000;
  let sawStopped = false;
  while (Date.now() < stopDeadline) {
    try {
      const page = await httpCall({
        host: "127.0.0.1",
        port: nginxPort,
        method: "GET",
        path: "/",
        headers: publicHeaders,
      });
      if (page.status === 503 && page.body.includes("остановлено")) {
        sawStopped = true;
        break;
      }
    } catch {
      // nginx может на мгновение не ответить во время reload.
    }
    await sleep(400);
  }
  if (!sawStopped) {
    throw new Error("stopped page was not served");
  }
  const restarted = await platformRequest(base, "POST", `/api/apps/${appId}/start`, cookie);
  if (restarted.status !== 200) {
    throw new Error(`second start failed: ${restarted.status} ${restarted.body.toString("utf8")}`);
  }
  await waitRuntime(base, cookie, appId, "running", 180000);
  const raw = await waitTables("127.0.0.1", nginxPort, publicHeaders);
  const payload = JSON.parse(raw.toString("utf8"));
  const titles = payload.tables
    .filter((item) => item.name === "notes")
    .flatMap((item) => item.rows.map((row) => row.title));
  if (JSON.stringify(titles) !== JSON.stringify(["первая", "вторая"])) {
    throw new Error(`persisted rows mismatch: ${JSON.stringify(titles)}`);
  }
  console.log(`PLATFORM_OK url=${expected} app_id=${appId}`);
}

const resumeId = process.env.PLATFORM_APP_ID || "";
if (resumeId !== "") {
  resume(resumeId).catch((error) => {
    console.error(error instanceof Error ? error.stack ?? error.message : String(error));
    process.exit(1);
  });
} else {
  main().catch((error) => {
    console.error(error instanceof Error ? error.stack ?? error.message : String(error));
    process.exit(1);
  });
}
