import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { english } from "./messages";

export type Message = keyof typeof english;
export type Locale = "zh-CN" | "en";
export type Translate = (message: Message, ...args: Array<string | number>) => string;

const STORAGE_KEY = "sema.interface-language";

function parseLocale(value: string | null): Locale | null {
  return value === "en" || value === "zh-CN" ? value : null;
}

function browserLocale(): Locale {
  return /^zh(?:-|$)/i.test(navigator.language) ? "zh-CN" : "en";
}

function initialLocale(): Locale {
  try {
    return parseLocale(localStorage.getItem(STORAGE_KEY)) ?? browserLocale();
  } catch {
    return browserLocale();
  }
}

function translator(locale: Locale): Translate {
  return (message, ...args) =>
    (locale === "en" ? english[message] : message).replace(/\{(\d+)\}/g, (placeholder, index) =>
      args[Number(index)]?.toString() ?? placeholder,
    );
}

const LocaleContext = createContext<{ locale: Locale; setLocale: (locale: Locale) => void; t: Translate }>({
  locale: "zh-CN",
  setLocale: () => {},
  t: translator("zh-CN"),
});

export function LocaleProvider({ children }: { children: ReactNode }) {
  const [locale, setSelectedLocale] = useState(initialLocale);
  const setLocale = useCallback((next: Locale) => {
    setSelectedLocale(next);
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // Changing the current window's language still works when storage is disabled.
    }
  }, []);

  useEffect(() => {
    document.documentElement.lang = locale;
  }, [locale]);

  useEffect(() => {
    const update = (event: StorageEvent) => {
      if (event.key === STORAGE_KEY) setSelectedLocale(parseLocale(event.newValue) ?? browserLocale());
    };
    window.addEventListener("storage", update);
    return () => window.removeEventListener("storage", update);
  }, []);

  const value = useMemo(() => ({ locale, setLocale, t: translator(locale) }), [locale, setLocale]);
  return <LocaleContext.Provider value={value}>{children}</LocaleContext.Provider>;
}

export function useLocale() {
  return useContext(LocaleContext);
}
