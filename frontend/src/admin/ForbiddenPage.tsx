import { RackMeta } from "../layout/Rack";

export function ForbiddenPage() {
  return (
    <main className="shell">
      <section className="sheet forbidden">
        <RackMeta unit="ДОСТУП" serial="ОТКАЗАНО" revision="403" />
        <div className="forbidden-grid">
        <span className="forbidden-code">403</span>
        <h1>Недостаточно прав</h1>
      </div>
      </section>
    </main>
  );
}
