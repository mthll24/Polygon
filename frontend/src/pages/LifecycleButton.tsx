import { IconButton } from "../layout/IconButton";
import { lifecycle } from "./statusTone";

type Props = {
  state: ReturnType<typeof lifecycle>;
  busy: boolean;
  disabled: boolean;
  failed: boolean;
  onClick: () => void;
  stopOnly?: boolean;
};

export function LifecycleButton({ state, stopOnly, ...props }: Props) {
  const { canStart, canStop, status } = state;
  const stopping = status === "stopping";
  if (!canStop && !stopping && (!canStart || stopOnly)) return null;
  const label = canStart ? "Запустить" : stopping ? "Останавливается" : "Остановить";
  return (
    <IconButton
      {...props}
      code={canStart ? "play" : "stop"}
      label={label}
      busy={props.busy || stopping}
      progressing={canStop && (status === "starting" || status === "pending")}
    />
  );
}
