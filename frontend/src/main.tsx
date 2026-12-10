import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./cabinet.css";
import "./themes/frosted.css";

const rootElement = document.getElementById("root");
if (rootElement === null) {
  throw new Error("Root element #root is missing");
}

createRoot(rootElement).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
