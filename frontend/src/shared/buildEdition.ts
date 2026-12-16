export type BuildEdition = "account" | "local_key";

export const DEFAULT_BUILD_EDITION: BuildEdition = "account";

export function normalizeBuildEdition(
  value: string | null | undefined,
): BuildEdition {
  const normalized = (value || "").trim();
  if (!normalized) return DEFAULT_BUILD_EDITION;
  if (normalized === "account" || normalized === "local_key") {
    return normalized;
  }
  throw new Error(
    `VITE_HARRY_EDITION must be "account" or "local_key" (received "${normalized}")`,
  );
}

export const BUILD_EDITION = normalizeBuildEdition(
  import.meta.env.VITE_HARRY_EDITION,
);
export const IS_ACCOUNT_EDITION = BUILD_EDITION === "account";
