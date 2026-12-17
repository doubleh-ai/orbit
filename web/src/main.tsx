import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./styles/prism-design.css";
import App from "./App";
import { registerPwaInstallListener } from "./pwaInstall";
import "./styles/premium.css";
import "./styles/conversation.css";
import "./styles/minimal.css";
import "./vendor/dh-companion/dh-companion.esm.js";

if (!document.documentElement.dataset.launchError) {
  registerPwaInstallListener();
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js?v=0194").catch(() => undefined);
  });
}
