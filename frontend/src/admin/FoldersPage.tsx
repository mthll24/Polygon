import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import {
  checkFolder, getFolderDependencies, getGrantImpact, getGrants, listAdminFolders, putGrant, removeFolder, saveFolder,
  type FolderDependencies,
  type Access, type AdminFolder, type ApiResult, type UserFolder,
} from "../api/resources";
import { errorText } from "../api/errors";
import { DialogCancel, Modal, Retry } from "../layout/Controls";
import { RackButton, RackHeading } from "../layout/Rack";

async function result<T>(request: Promise<ApiResult<T>>) {
  const response = await request.catch(() => null);
  if (!response) throw new Error("Нет ответа от сервера");
  if (!response.ok) throw new Error(errorText(response.status, response.body));
  return response.data;
}

function FolderTitle({ folder }: { folder: AdminFolder | UserFolder }) {
  return <div className="folder-title">
    <div className="row-actions">
      <strong>{folder.name}</strong>
      <span className="folder-state" data-online={folder.available}>
        {folder.available ? "Доступна" : "Недоступна"}
      </span>
    </div>
    <code>{folder.path}</code>
  </div>;
}

function Dependencies({ folder, close }: { folder: AdminFolder; close: () => void }) {
  const [data, setData] = useState<FolderDependencies>();
  const [error, setError] = useState("");
  const [attempt, retry] = useState(0);
  useEffect(() => {
    let active = true;
    setError("");
    void result(getFolderDependencies(folder.id))
      .then(response => { if (active) setData(response); })
      .catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [folder.id, attempt]);
  return <Modal title={"Связи · " + folder.name} close={close}>
    <code>{folder.path}</code>
    {error ? <><p role="alert">{error}</p>
      <button className="btn" onClick={() => retry(n => n + 1)}>Повторить</button></>
      : !data ? <p role="status">Загружаем связи…</p> : <>
        <p>Для удаления из реестра владелец должен отключить папку в настройках приложений. Права пользователей можно отозвать в их карточках.</p>
        <h3>Приложения · {data.apps.length}</h3>
        {data.apps.map(app => <div key={app.id}>
          <Link className="addr" to={"/admin/apps?app=" + encodeURIComponent(app.id)}>{app.slug}</Link> · {app.owner}
        </div>)}
        <h3>Пользователи · {data.users.length}</h3>
        {data.users.map(user => <div key={user.id}>
          <Link className="addr" to={"/admin/users/" + encodeURIComponent(user.id) + "?tab=folders"}>
            {user.username}
          </Link> · {accessLabel(user.mode)}
        </div>)}
        {!data.users.length && !data.apps.length && <p>Связей уже нет. Обновите реестр.</p>}
      </>}
  </Modal>;
}

export function FoldersPage() {
  const [linked, setLinked] = useState<AdminFolder>();
  const [folders, setFolders] = useState<AdminFolder[]>();
  const [root, setRoot] = useState("");
  const [configured, setConfigured] = useState<boolean>();
  const [editor, setEditor] = useState<{ id: string | null; name: string; path: string }>();
  const [removing, setRemoving] = useState<AdminFolder>();
  const [busy, setBusy] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const locked = folders?.some(f => f.id === editor?.id && (f.apps || f.users));
  async function load() {
    const data = await result(listAdminFolders());
    setRoot(data.root);
    setConfigured(data.configured);
    setFolders(data.items);
  }
  async function run(key: string, action: () => Promise<void>) {
    if (busy) return;
    setBusy(key);
    setError("");
    setNotice("");
    try { await action(); }
    catch (e) {
      if (key === "load") {
        setRoot("");
        setFolders(undefined);
        setConfigured(undefined);
        setError("Не удалось загрузить реестр папок. " + (e as Error).message);
      } else setError((e as Error).message);
    }
    finally { setBusy(""); }
  }
  useEffect(() => { void run("load", load); }, []);
  function close() {
    setEditor(undefined);
    setRemoving(undefined);
    setError("");
  }
  function save(event: FormEvent) {
    event.preventDefault();
    if (!editor) return;
    void run("save", async () => {
      await result(saveFolder(editor.id, editor.name.trim(), editor.path.trim()));
      close();
      setNotice(editor.id ? "Изменения сохранены." : "Папка добавлена. Назначьте доступ в карточке пользователя.");
      await load();
    });
  }
  const alert = error && <p className="notice" role="alert">{error}</p>;
  return <section className="page folders-page" aria-label="Реестр сетевых папок">
    <RackHeading title="Сетевые папки" description="Добавьте папки Linux-сервера и назначьте права в карточке пользователя."
      actions={<RackButton code="+" variant="primary" disabled={!!busy || !root} onClick={() => {
        setError(""); setEditor({ id: null, name: "", path: root + "/" });
      }}>Добавить папку</RackButton>} />
    <div className="toolbar">
      <Link className="addr" to="/admin/users">Перейти к пользователям</Link>
      <RackButton code="↻" disabled={!!busy} onClick={() => void run("load", load)}>Обновить</RackButton>
    </div>
    {!editor && !removing && (error && !folders
      ? <Retry message={error} retry={() => void run("load", load)} />
      : alert)}
    {configured === false && <div className="sheet card-section folder-title" role="status">
      <strong>Сетевой каталог не подключён к платформе</strong>
      <p className="muted">На Linux-сервере подключите <code>{root}</code> к API и воркеру через <code>docker-compose.network-folders.yml</code>. Пока можно подготовить реестр и права.</p>
    </div>}
    {notice && <p role="status">{notice}</p>}
    {busy === "load" && <p role="status">Проверяем подключения…</p>}
    {folders && <section className="sheet folder-registry">
      {!folders.length && <div className="card-section stack">
        <h2>Папок пока нет</h2>
        <p className="muted">Добавьте путь к сетевому каталогу внутри <code>{root}</code>. Доступ по умолчанию закрыт.</p>
      </div>}
      {folders.map(folder => <article className="folder-row" key={folder.id} aria-label={folder.name}>
        <div className="folder-title">
          <FolderTitle folder={folder} />
          <small>Пользователи · {folder.users}　Приложения · {folder.apps}</small>
        </div>
        <div className="row-actions">
          <RackButton code="↻" aria-label={"Проверить · " + folder.name} disabled={!!busy} onClick={() => void run(folder.id, async () => {
            const { available } = await result(checkFolder(folder.id));
            setFolders(folders.map(f => f.id === folder.id ? { ...f, available } : f));
            setNotice(folder.name + (available ? " · Каталог доступен для чтения." : " · Проверьте сетевое монтирование, путь и доступ сервисной учётной записи."));
          })}>{busy === folder.id ? "Проверяем…" : "Проверить"}</RackButton>
          <RackButton code="edit" aria-label={"Изменить · " + folder.name} disabled={!!busy} onClick={() => {
            setError(""); setEditor({ id: folder.id, name: folder.name, path: folder.path });
          }}>Изменить</RackButton>
          {folder.users || folder.apps ? (
            <button type="button" className="btn" disabled={!!busy} aria-haspopup="dialog"
              aria-label={"Связи · " + folder.name} onClick={() => setLinked(folder)}>
              Связи · {folder.users + folder.apps}
            </button>
          ) : <RackButton variant="danger" code="DEL" disabled={!!busy} aria-label={"Удалить · " + folder.name} onClick={() => {
            setError(""); setRemoving(folder);
          }}>Удалить</RackButton>}
        </div>
      </article>)}
    </section>}
    {editor && <Modal title={editor.id ? "Изменить папку" : "Новая сетевая папка"} close={close} busy={!!busy}>
      <form className="stack" onSubmit={save}>
        <label className="field">Название
          <input required autoFocus maxLength={100} placeholder="Входящие документы" value={editor.name}
            onChange={e => setEditor({ ...editor, name: e.target.value })} />
        </label>
        <label className="field">Путь на сервере
          <input required readOnly={locked} spellCheck={false} maxLength={1024} value={editor.path}
            onChange={e => setEditor({ ...editor, path: e.target.value })} />
          <small>{locked ? "Чтобы изменить путь, отключите папку у приложений и отзовите права пользователей." :
            "Например, " + root + "/input. Сетевой диск должен быть подключён на ВМ по SMB или NFS."}</small>
        </label>
        <p className="muted">Доступ распространяется на содержимое папки, включая вложенные каталоги. Проверка не изменяет файлы.</p>
        {alert}
        <div className="panel-actions">
          <DialogCancel disabled={!!busy} />
          <button className="btn primary" disabled={!!busy || !editor.name.trim() || !editor.path.trim().startsWith(root + "/") || editor.path.trim() === root + "/"}>
            {busy ? "Сохраняем…" : "Сохранить"}
          </button>
        </div>
      </form>
    </Modal>}
    {linked && <Dependencies folder={linked} close={() => setLinked(undefined)} />}
    {removing && <Modal title={"Удалить «" + removing.name + "» из реестра?"} close={close} busy={!!busy}>
      <div className="stack">
        <p>Файлы на сетевом диске сохранятся.</p>
        {alert}
        <div className="panel-actions">
          <DialogCancel initial disabled={!!busy} />
          <button className="btn destructive" disabled={!!busy}
            onClick={() => void run("remove", async () => {
              await result(removeFolder(removing.id)); close(); await load();
            })}>Удалить из реестра</button>
        </div>
      </div>
    </Modal>}
  </section>;
}

function RestrictionDialog({ userId, username, folder, mode, close, confirm }: {
  userId: string; username: string; folder: UserFolder; mode: Access;
  close: () => void; confirm: (expected: string[]) => void;
}) {
  const [attempt, retry] = useState(0);
  const [expected, setExpected] = useState<string[]>();
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(10_000)]);
    setError("");
    void result(getGrantImpact(userId, folder.id, mode, signal)).then(data => {
      if (controller.signal.aborted) return;
      if (data.previous !== folder.mode) {
        setError("Права уже изменились. Закройте окно и обновите права.");
      } else if (Array.isArray(data.stopping)) {
        setExpected(data.stopping);
      } else {
        setError("Не удалось определить список приложений.");
      }
    }).catch(() => {
      if (!controller.signal.aborted) setError("Не удалось проверить приложения. Права не изменены.");
    });
    return () => controller.abort();
  }, [userId, folder, mode, attempt]);
  return <Modal compact title="Ограничить доступ?" close={close}>
    <p><strong>{username}</strong> · {folder.name}<br /><code>{folder.path}</code></p>
    <p>{accessLabel(folder.mode)} → {accessLabel(mode)}</p>
    {error ? <div className="stack">
      <p role="alert">{error}</p>
      <button className="btn" onClick={() => retry(n => n + 1)}>Проверить ещё раз</button>
    </div> : <div role="status">
      {expected === undefined ? "Проверяем приложения…" : expected.length === 0
        ? "Остановка приложений не потребуется."
        : <><strong>В очередь на остановку попадут ({expected.length})</strong>
          <ul>{expected.map(slug => <li key={slug}>{slug}</li>)}</ul></>}
    </div>}
    <p className="muted">Подключения сохранятся. Для повторного запуска нужны соответствующие права.</p>
    <div className="row-actions dialog-actions">
      <DialogCancel initial />
      <button className="btn dialog-warning" disabled={!expected}
        onClick={() => expected && confirm(expected)}>Ограничить доступ</button>
    </div>
  </Modal>;
}

export function FolderPermissions({ userId, username = userId }: { userId: string; username?: string }) {
  const [items, setItems] = useState<UserFolder[]>();
  const [draft, setDraft] = useState<Record<string, Access>>({});
  const [restriction, setRestriction] = useState<{ folder: UserFolder; mode: Access } | null>(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  async function load() {
    setBusy("load"); setError(""); setNotice("");
    try {
      setItems((await result(getGrants(userId))).items);
      setDraft({});
    } catch (e) {
      setItems(undefined);
      setError("Не удалось загрузить права пользователя. " + (e as Error).message);
    }
    finally { setBusy(""); }
  }
  useEffect(() => { void load(); }, [userId]);
  async function apply(folder: UserFolder, mode: Access, expected?: string[]) {
    setBusy(folder.id); setError(""); setNotice("");
    try {
      const { stopping } = await result(putGrant(userId, folder.id, folder.mode, mode, expected));
      setItems(items?.map(f => f.id === folder.id ? { ...f, mode } : f));
      setNotice(folder.name + " · Права сохранены." + (stopping.length ?
        " В очереди на остановку — " + stopping.join(", ") + ". Проверьте статус в разделе «Ресурсы»." : ""));
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(""); }
  }
  return <section className="sheet folder-registry" aria-label="Доступ к сетевым папкам">
    <div className="card-section stack">
      <div className="section-head"><h2>Доступ к папкам</h2>
        <button className="btn" disabled={!!busy} onClick={() => void load()}>Обновить права</button>
      </div>
      <p className="muted">Пользователь сможет подключать разрешённые папки к своим приложениям. <Link className="addr" to="/admin/shared-folders">Реестр папок</Link></p>
      {items?.length === 0 && <p>Сначала добавьте папку в реестр.</p>}
      {busy === "load" && <p role="status">Загружаем права…</p>}
      {notice && <p role="status">{notice}</p>}
      {error && (!items
        ? <Retry message={error} retry={() => void load()} />
        : <p role="alert" className="notice">{error}</p>)}
    </div>
    {items?.map(folder => {
      const next = draft[folder.id] ?? folder.mode;
      const changed = next !== folder.mode;
      const reduce = changed && folder.mode !== "none" && next !== "rw";
      return <article key={folder.id} className="folder-row">
        <FolderTitle folder={folder} />
        <div className="row-actions">
          <label className="field">
            <select aria-label={"Доступ к папке " + folder.name} value={next} disabled={!!busy}
              onChange={e => setDraft({ ...draft, [folder.id]: e.target.value as Access })}>
              <option value="none">Нет доступа</option>
              <option value="ro">Только чтение</option>
              <option value="rw">Чтение и запись</option>
            </select>
          </label>
          <button className={"btn " + (reduce ? "danger" : "primary")} disabled={!!busy || !changed}
            onClick={() => {
              if (reduce) setRestriction({ folder, mode: next });
              else void apply(folder, next);
            }}>{busy === folder.id ? "Сохраняем…" : reduce ? "Ограничить доступ" : "Сохранить"}</button>
        </div>
        {changed && <small>Текущий доступ · {accessLabel(folder.mode)} → {accessLabel(next)}</small>}
        {reduce && <small>Приложения, которым не хватит прав, будут остановлены. Их подключения сохранятся.</small>}
        {changed && next === "rw" && <small>Приложения смогут изменять и удалять файлы в пределах прав сервисной учётной записи.</small>}
      </article>;
    })}
    {restriction && <RestrictionDialog userId={userId} username={username} {...restriction}
      close={() => setRestriction(null)} confirm={expected => {
        setRestriction(null);
        if (!busy) void apply(restriction.folder, restriction.mode, expected);
      }} />}
  </section>;
}
function accessLabel(mode: Access): string {
  return mode === "rw" ? "Чтение и запись" : mode === "ro" ? "Только чтение" : "Нет доступа";
}
