import { BrowserRouter } from "react-router";
import { cabinetRouter } from "./router";
import { CabinetSessionProvider } from "./session/useCabinetSession";

export function App() {
  return (
    <BrowserRouter>
      <CabinetSessionProvider>{cabinetRouter()}</CabinetSessionProvider>
    </BrowserRouter>
  );
}
