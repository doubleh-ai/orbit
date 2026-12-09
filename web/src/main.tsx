import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./vendor/dh-companion/dh-companion.esm.js";
import "./styles/prism-design.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js?v=090").catch(() => undefined);
  });
}
