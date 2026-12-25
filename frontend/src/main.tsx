import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./index.css";
import { syncStandaloneClass } from "./utils/pwa";

syncStandaloneClass();

if ("serviceWorker" in navigator && import.meta.env.PROD) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {
      // Non-fatal if browser blocks SW in private/insecure context
    });
  });
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
