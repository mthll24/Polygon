#!/usr/bin/env node
// Локальный туннель к базе приложения Полигона.
// Слушает 127.0.0.1 и печатает порт, который вводят в IDE.
// Каждое TCP-подключение открывает WebSocket кабинета с токеном владельца.

import net from "node:net";

const BUFFER_LIMIT = 1024 * 1024;

function argument(name) {
  const index = process.argv.indexOf(`--${name}`);
  if (index === -1 || index + 1 >= process.argv.length) {
    process.stderr.write(`Нужен аргумент --${name}\n`);
    process.exit(1);
  }
  return process.argv[index + 1];
}

function websocketUrl(origin, appId, token) {
  const base = origin.replace(/\/$/, "");
  if (!/^https?:\/\//.test(base)) {
    process.stderr.write("Адрес кабинета должен начинаться с http:// или https://\n");
    process.exit(1);
  }
  const wsOrigin = base.replace(/^http/, "ws");
  const app = encodeURIComponent(appId);
  const query = encodeURIComponent(token);
  return `${wsOrigin}/api/apps/${app}/database/tunnel/ws?token=${query}`;
}

function bridge(socket, target) {
  const pending = [];
  let buffered = 0;
  let opened = false;
  const ws = new WebSocket(target);
  ws.binaryType = "arraybuffer";

  const fail = () => {
    socket.destroy();
    if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
      ws.close();
    }
  };

  socket.on("error", fail);
  socket.on("close", () => {
    if (ws.readyState === WebSocket.OPEN) {
      ws.close();
    }
  });
  socket.on("data", (chunk) => {
    const bytes = new Uint8Array(chunk);
    if (!opened) {
      buffered += bytes.byteLength;
      if (buffered > BUFFER_LIMIT) {
        fail();
        return;
      }
      pending.push(bytes);
      return;
    }
    if (ws.readyState === WebSocket.OPEN) {
      ws.send(bytes);
    }
  });

  ws.addEventListener("open", () => {
    opened = true;
    for (const chunk of pending) {
      ws.send(chunk);
    }
    pending.length = 0;
  });
  ws.addEventListener("message", (event) => {
    const payload = event.data;
    if (typeof payload === "string") {
      socket.write(payload);
      return;
    }
    socket.write(Buffer.from(payload));
  });
  ws.addEventListener("error", fail);
  ws.addEventListener("close", () => {
    socket.end();
  });
}

const origin = argument("url");
const appId = argument("app");
const token = argument("token");
const target = websocketUrl(origin, appId, token);
const server = net.createServer((socket) => {
  socket.setNoDelay(true);
  bridge(socket, target);
});

server.listen(0, "127.0.0.1", () => {
  const address = server.address();
  if (address === null || typeof address === "string") {
    process.stderr.write("Не удалось занять 127.0.0.1\n");
    process.exit(1);
  }
  process.stdout.write("host: 127.0.0.1\n");
  process.stdout.write(`port: ${address.port}\n`);
});
