import { lazy, type ComponentType } from "react";
import { Retry } from "./layout/Controls";

function PageLoadError() {
  // A deployment can replace the hashed file while the cabinet is open.
  return <Retry message="Не удалось загрузить раздел. Обновите страницу." retry={() => window.location.reload()} />;
}

export function lazyPage<Props extends object>(load: () => Promise<ComponentType<Props>>) {
  return lazy(async (): Promise<{ default: ComponentType<Props> }> => {
    try {
      return { default: await load() };
    } catch (error) {
      console.error("Не удалось загрузить раздел", error);
      return { default: PageLoadError };
    }
  });
}
