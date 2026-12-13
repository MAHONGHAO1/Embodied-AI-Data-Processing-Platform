import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';

export type StudioLang = 'zh' | 'en';

interface I18nContextValue {
  lang: StudioLang;
  setLang: (next: StudioLang) => void;
  toggleLang: () => void;
  t: (zh: string, en: string) => string;
}

const STORAGE_KEY = 'robodata-studio-lang';

export function safeGetStorage(key: string): string | null {
  if (typeof window === 'undefined') return null;
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function safeSetStorage(key: string, value: string): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // ignore storage quota / restricted profile errors
  }
}

export function safeRemoveStorage(key: string): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.removeItem(key);
  } catch {
    // ignore storage errors
  }
}

function readInitialLang(): StudioLang {
  if (typeof window === 'undefined') return 'zh';
  try {
    const params = new URLSearchParams(window.location.search);
    const q = params.get('lang')?.toLowerCase();
    if (q === 'en' || q === 'zh') return q;
  } catch {
    // ignore malformed search string
  }
  const saved = safeGetStorage(STORAGE_KEY);
  if (saved === 'en' || saved === 'zh') return saved;
  const navLang = (window.navigator?.language || '').toLowerCase();
  if (navLang && !navLang.startsWith('zh')) return 'en';
  return 'zh';
}

const I18nContext = createContext<I18nContextValue>({
  lang: 'zh',
  setLang: () => {},
  toggleLang: () => {},
  t: (zh) => zh,
});

export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<StudioLang>(readInitialLang);

  useEffect(() => {
    safeSetStorage(STORAGE_KEY, lang);
    document.documentElement.lang = lang === 'en' ? 'en' : 'zh-CN';
    document.title =
      lang === 'en'
        ? 'RoboData Studio · Embodied Data QC & Refinery'
        : 'RoboData Studio · 具身数据极速洗片工作台';
  }, [lang]);

  const setLang = useCallback((next: StudioLang) => {
    setLangState(next);
  }, []);

  const toggleLang = useCallback(() => {
    setLangState((prev) => (prev === 'zh' ? 'en' : 'zh'));
  }, []);

  const t = useCallback(
    (zh: string, en: string) => (lang === 'en' ? en : zh),
    [lang],
  );

  const value = useMemo(
    () => ({ lang, setLang, toggleLang, t }),
    [lang, setLang, toggleLang, t],
  );

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nContextValue {
  return useContext(I18nContext);
}
