import { BrowserRouter } from "react-router";
import { cabinetRouter } from "./router";

export function App() {
  return <BrowserRouter>{cabinetRouter()}</BrowserRouter>;
}
