import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { makeT } from "./src/i18n/dictionary";

export default defineConfig({
  plugins: [react(), {
    // The service worker reads this inert list from the same HTML as the
    // entry script. No extra manifest request or eager downloads on navigation.
    name: "orbit-offline-pages",
    transformIndexHtml(source, { bundle }) {
      // The very first script may fail, so the recovery copy must ship in HTML.
      const html = source.replace(/\{\{boot:(\w+)\}\}/g, (_, key) =>
        (["zh", "en"] as const).map(locale => {
          const text = makeT(locale)(key).replaceAll("&", "&amp;").replaceAll("<", "&lt;");
          return `<span lang="${locale}">${text}</span>`;
        }).join(""));
      if (!bundle) return html;
      const pages = Object.values(bundle)
        .filter(chunk => chunk.type === "chunk" && !chunk.isEntry)
        .map(chunk => "/" + chunk.fileName);
      return { html, tags: [{ tag: "meta", injectTo: "head", attrs: { name: "orbit-pages", content: pages.join(" ") } }] };
    },
  }],
  server: { proxy: { "/api": "http://localhost:8095" } },
  // Preserve global theme precedence regardless of the order pages open.
  build: {
    outDir: "dist", sourcemap: false, cssCodeSplit: false,
    // Keep small shared helpers from turning one navigation into many round trips.
    rollupOptions: {
      output: {
        experimentalMinChunkSize: 8000,
        manualChunks(id) {
          // Keep reusable code stable across app edits, and avoid a separate
          // network round trip for each shared glyph on a cold navigation.
          if (/\/node_modules\/(react|react-dom|scheduler|lucide-react)\//.test(id)) return "ui-runtime";
          if (id.endsWith("/src/i18n/dictionary.ts")) return "dictionary";
        },
      },
    },
  },
});
