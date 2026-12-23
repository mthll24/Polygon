import { createBrowserRouter, RouterProvider } from "react-router";
import { cabinetRouter } from "./router";
import { CabinetSessionProvider } from "./session/useCabinetSession";

const router = createBrowserRouter([{
  path: "*",
  element: <CabinetSessionProvider>{cabinetRouter()}</CabinetSessionProvider>,
}]);

export function App() {
  return <RouterProvider router={router} />;
}
