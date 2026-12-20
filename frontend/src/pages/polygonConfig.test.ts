import { describe, expect, it } from "vitest";
import { envPayload, envProblem, mergeEnv, parseConfig, readConfig, sameDatabases } from "./polygonConfig";

const base = { version: 1, container_port: 8080, data_path: "/data", env: [] };
const parse = (patch: object) => parseConfig(JSON.stringify({ ...base, ...patch }), []);

describe("polygon.json v1", () => {
  it("distinguishes a missing database list from clearing it and ignores JSON key order", () => {
    expect(parse({}).databases).toBeUndefined();
    expect(parse({ databases: [] }).databases).toEqual([]);
    const sqlite = { path: "/data/incoming.sqlite", purpose: "Строки", engine: "SQLite" };
    expect(sameDatabases(parse({ databases: [sqlite] }).databases, [sqlite])).toBe(true);
    expect(sameDatabases([], undefined)).toBe(false);
  });

  it("rejects secret fields, invalid ports and oversized database descriptions", () => {
    const item = { engine: "PostgreSQL", purpose: "Настройки" };
    for (const databases of [null, {}, [null], [{ ...item, password: "secret" }], [{ ...item, port: 65536 }],
      [{ ...item, port: "5432" }], [{ ...item, database: "postgres://secret" }], [{ ...item, purpose: " " }],
      [{ ...item, engine: "a".repeat(65) }], Array(500).fill(item)]) {
      expect(() => parse({ databases })).toThrow();
    }
  });

  it("round trips strings exactly and removes editor-only metadata", () => {
    const value = '  кириллица 😀\n"\\= $PATH # \r\n  ';
    const env = [{ name: "TEXT", value }, { name: "_EMPTY", value: "" }];
    expect(envPayload(parse({ env }).env)).toEqual(env);
    expect(envProblem(parse({ env: [{ name: "KEY", value: null, required: true }] }).env))
      .toContain("Требуется значение");
  });

  it("keeps existing secrets for placeholders, ordering, and values absent from the file", () => {
    const current = [{ name: "KEY", value: "existing" }, { name: "KEEP", value: "1" }];
    const env = [{ name: "ADDED", value: "2" }, { name: "KEY", value: null, required: true }];
    const incoming = parseConfig(JSON.stringify({ ...base, env }), current);
    expect(envPayload(mergeEnv(current, incoming.env))).toEqual([...current, env[0]]);
  });

  it("enforces byte and count limits before and after merging", () => {
    const env = Array.from({ length: 64 }, (_, index) => ({ name: "N" + index, value: "Я".repeat(4096) }));
    const full = parse({ env });
    expect(envProblem(full.env)).toBe("");
    expect(envProblem(mergeEnv([{ name: "OLD", value: "a" }], full.env))).toContain("64");
    expect(() => parse({ env: [...env, { name: "EXTRA", value: "" }] })).toThrow("64");
    expect(() => parse({ env: [{ name: "X", value: "Я".repeat(4097) }] })).toThrow("8192");
  });

  it("rejects broken or ambiguous fields", () => {
    for (const patch of [
      { version: "1" }, { version: 2 }, { wrong: true }, { env: {} },
      ...[0, 65536, 1.5, "80"].map(container_port => ({ container_port })),
      ...["/", "//data", "../db", "/var/./run/secrets", "/proc", "/dev/a", "/a:b", "/sys", "/run", "/a/../b"]
        .map(data_path => ({ data_path })),
      ...[null, 2, "a\0b", "\ud800"].map(value => ({ env: [{ name: "X", value }] })),
      ...["", "a", "1AB", "A B", "A\n"].map(name => ({ env: [{ name, value: "" }] })),
      { env: [{ name: "X", value: "a" }, { name: "X", value: "b" }] },
      { env: [{ name: "X", value: "a", required: 1 }] },
    ]) expect(() => parse(patch)).toThrow();
    expect(() => parseConfig('{"value":"private"', [])).toThrow("Проверьте синтаксис");
  });

  it("rejects oversized and non-UTF-8 files", async () => {
    await expect(readConfig(new File([new Uint8Array(1048577)], "large.json"), [])).rejects.toThrow("1 МиБ");
    const malformed = { size: 1, arrayBuffer: async () => new Uint8Array([0xff]).buffer } as File;
    await expect(readConfig(malformed, [])).rejects.toThrow("UTF-8");
  });
});
