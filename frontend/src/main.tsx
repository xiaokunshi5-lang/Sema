import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "@fontsource-variable/noto-sans-sc";
import "./styles/theme.css";
import "./styles/design-system.css";
import "./styles/account-gate.css";
import "./styles/monitor.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
