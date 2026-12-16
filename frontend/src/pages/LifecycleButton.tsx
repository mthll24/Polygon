import { useState } from "react";
import { ConfirmDialog } from "../layout/Controls";
import { IconButton } from "../layout/IconButton";
import { lifecycle } from "./statusTone";

type Props = {
  state: ReturnType<typeof lifecycle>;
  busy: boolean;
  disabled: boolean;
  failed: boolean;
  onClick: () => void;
  stopOnly?: boolean;
  name: string;
  owner?: string;
};

export function LifecycleButton({ state, stopOnly, name, owner, onClick, ...props }: Props) {
  const [confirming, setConfirming] = useState(false);
  const { canStart, canStop, status } = state;
  const stopping = status === "stopping";
  if (!confirming && !canStop && !stopping && (!canStart || stopOnly)) return null;
  const label = canStart ? "Запустить" : stopping ? "Останавливается" : "Остановить";
  const code = canStart ? "play" : "stop";
  const subject = owner ? name + " · " + owner : name;
  const action = () => canStart ? onClick() : setConfirming(true);
  const available = canStop && !props.disabled && !props.busy && !stopping;
  return (
    <>
      <IconButton {...props} code={code} label={label + " " + subject} tooltip={label}
        aria-haspopup={canStart ? undefined : "dialog"} busy={props.busy || stopping}
        progressing={canStop && (status === "starting" || status === "pending")} onClick={action} />
      {confirming && (
        <ConfirmDialog title={"Остановить «" + subject + "»?"} label={available ? "Остановить" : "Закрыть"}
          close={() => setConfirming(false)} confirm={() => {
            setConfirming(false);
            if (available) onClick();
          }}>
          <p>{available ? "Приложение перестанет отвечать по своему адресу до следующего запуска." :
            "Состояние приложения изменилось. Проверьте доступные действия."}</p>
        </ConfirmDialog>
      )}
    </>
  );
}
