import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { App, CaInfo } from "../api/types";
import { previewTls, updateSettings } from "../api/resources";
import { SettingsEditor } from "./SettingsEditor";
import { initialTlsDraft, tlsPatch, tlsProblem, TlsSummary } from "./TlsCertificatesEditor";
import { parseConfig } from "./polygonConfig";

vi.mock("../api/resources", async importOriginal => ({
  ...await importOriginal<typeof import("../api/resources")>(),
  previewTls: vi.fn(), updateSettings: vi.fn(),
}));

afterEach(() => { cleanup(); vi.resetAllMocks(); });

if (!HTMLDialogElement.prototype.showModal) {
  HTMLDialogElement.prototype.showModal = function() { this.open = true; };
  HTMLDialogElement.prototype.close = function() { this.open = false; };
}

const cert: CaInfo = {
  subject: "CN=Example", issuer: "CN=Example", fingerprint: "ab".repeat(32),
  valid_from: "2025-01-01T00:00:00Z", valid_until: "2035-01-01T00:00:00Z",
};
const app: App = {
  id: "a", image_id: "i", slug: "demo", container_port: 8080, data_path: "/data",
  env: [], settings_version: 2, url: "https://demo.example", runtime_status: "running", desired_state: "running",
};
const pem = "-----BEGIN CERTIFICATE-----\nZGVtbw==\n-----END CERTIFICATE-----\n";
const tls = { profile: "node", certificates: [cert], state: "mounted", error: null } as const;
function upload(text: string) {
  fireEvent.change(screen.getByLabelText("Файлы CA"), {target: {files: [{size: text.length, text: async () => text}]}});
}

it("never submits a private key and displays a server rejection", async () => {
  render(<SettingsEditor app={app} close={vi.fn()} saved={vi.fn()} />);
  upload("-----BEGIN PRIVATE KEY-----");
  expect(await screen.findByText(/Выбран закрытый ключ/)).toBeTruthy();
  expect(previewTls).not.toHaveBeenCalled();
  vi.mocked(previewTls).mockResolvedValue({ok:false,status:422,body:{error:{code:"tls_invalid",message:"Срок действия истёк"}}});
  upload(pem);
  expect(await screen.findByText("Срок действия истёк")).toBeTruthy();
  expect(updateSettings).not.toHaveBeenCalled();
});

it("previews an upload, requires profile selection and keeps the draft through restart confirmation", async () => {
  vi.mocked(previewTls).mockResolvedValue({ok:true,status:200,data:{certificates:[cert]}});
  vi.mocked(updateSettings).mockResolvedValue({ok:true,status:200,data:app});
  const saved = vi.fn();
  render(<SettingsEditor app={app} close={vi.fn()} saved={saved} />);
  upload(pem);
  const profile = await screen.findByLabelText("Профиль подключения");
  expect(previewTls).toHaveBeenCalledWith("a", 2, pem);
  (profile as HTMLSelectElement).focus();
  expect(document.activeElement).toBe(profile);
  fireEvent.change(profile, {target:{value:"manual"}});
  expect(screen.getByText("/run/polygon/ca.pem")).toBeTruthy();
  fireEvent.change(profile, {target:{value:"node"}});
  fireEvent.click(screen.getByText("Сохранить и пересоздать"));
  expect(updateSettings).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Назад"));
  expect(screen.getByText("CN=Example")).toBeTruthy();
  fireEvent.click(screen.getByText("Сохранить и пересоздать"));
  fireEvent.click(screen.getByText("Подтвердить пересоздание"));
  await waitFor(() => expect(saved).toHaveBeenCalledWith(app,true));
  expect(updateSettings).toHaveBeenCalledWith("a", {
    settings_version:2, restart_confirmed:true, tls:{profile:"node",keep:[],pem}
  });
});

it("prevents a stale save and lets the owner cancel removal", () => {
  const close = vi.fn();
  const original = {...app, tls:{...tls,certificates:[cert]}};
  const {rerender} = render(<SettingsEditor app={original} close={close} saved={vi.fn()}/>);
  fireEvent.click(screen.getByRole("button",{name:"Удалить CN=Example"}));
  expect(screen.getByText(/будут отключены/)).toBeTruthy();
  rerender(<SettingsEditor app={{...original,settings_version:3}} close={close} saved={vi.fn()}/>);
  expect((screen.getByText("Сохранить и пересоздать") as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByText("Отмена"));
  expect(close).toHaveBeenCalled();
  expect(updateSettings).not.toHaveBeenCalled();
});

it("preserves CA during v1 import, reports reserved names and permits manual mode", () => {
  const original = {...tls, certificates:[cert]};
  const draft = initialTlsDraft(original);
  const config = parseConfig(JSON.stringify({
    version:1,container_port:8080,data_path:"/data",env:[{name:"NODE_EXTRA_CA_CERTS",value:"/other"}],
  }),[]);
  expect(tlsProblem(draft,config.env)).toContain("NODE_EXTRA_CA_CERTS");
  expect(tlsPatch(original,draft)).toBeUndefined();
  expect(tlsPatch(original,{...draft,items:[]})).toBeNull();
  expect(tlsProblem({...draft,profile:"manual"},config.env)).toBe("");
});

it("distinguishes mounted files from a successful application connection", () => {
  render(<TlsSummary tls={{...tls,certificates:[cert]}}/>);
  expect(screen.getByText(/Проверьте запрос/)).toBeTruthy();
});
