import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./styles/prism-design.css";
import App from "./App";
import "./styles/premium.css";
import "./vendor/dh-companion/dh-companion.esm.js";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js?v=0140").catch(() => undefined);
  });
}
