import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

declare const process: {
  platform: string;
  env: Record<string, string | undefined>;
  cwd: () => string;
};

const target = process.platform === "darwin" ? "safari16" : "chrome105";

function validatedBuildEdition(raw: string | undefined): "account" | "local_key" {
  const value = (raw || "").trim();
  if (!value) return "account";
  if (value === "account" || value === "local_key") return value;
  throw new Error(
    `VITE_HARRY_EDITION must be "account" or "local_key" (received "${value}")`,
  );
}

export default defineConfig(({ mode }) => {
  const fileEnv = loadEnv(mode, process.cwd(), "VITE_");
  const edition = validatedBuildEdition(
    process.env.VITE_HARRY_EDITION ?? fileEnv.VITE_HARRY_EDITION,
  );
  return {
    plugins: [react()],
    define: {
      "import.meta.env.VITE_HARRY_EDITION": JSON.stringify(edition),
    },
    build: {
      target,
      outDir: "dist",
      emptyOutDir: true,
    },
    server: {
      host: "127.0.0.1",
      port: 5173,
      strictPort: false,
    },
  };
});
