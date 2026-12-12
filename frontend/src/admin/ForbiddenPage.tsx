import { Link } from "react-router";
import { Empty } from "../layout/Controls";

export function ForbiddenPage({ missing = false }: { missing?: boolean }) {
  return (
    <main className="shell system-page">
      <section className="sheet">
        <Empty title={missing ? "404" : "403"} mood={missing ? "scan" : "squint"}>
          <h1>{missing ? "Страница не найдена" : "Недостаточно прав"}</h1>
          <Link className="btn primary" to={missing ? "/" : "/apps"}>
            {missing ? "На главную" : "Вернуться в кабинет"}
          </Link>
        </Empty>
      </section>
    </main>
  );
}
