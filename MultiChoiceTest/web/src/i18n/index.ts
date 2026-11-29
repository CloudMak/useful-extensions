import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';
import { en } from './en';
import { ru } from './ru';

export type Lang = 'en' | 'ru';
const STORAGE_KEY = 'qt_lang';

export function browserLanguage(): Lang {
  const langs = typeof navigator !== 'undefined' ? navigator.languages ?? [navigator.language] : [];
  return langs.some((l) => l?.toLowerCase().startsWith('ru')) ? 'ru' : 'en';
}

function storedLanguage(): Lang | null {
  try {
    const v = localStorage.getItem(STORAGE_KEY);
    return v === 'en' || v === 'ru' ? v : null;
  } catch {
    return null;
  }
}

/** Explicit choice ("en"/"ru") or null to follow the browser. */
export function getLanguageChoice(): Lang | null {
  return storedLanguage();
}

export function applyLanguage(choice: Lang | null) {
  try {
    if (choice) localStorage.setItem(STORAGE_KEY, choice);
    else localStorage.removeItem(STORAGE_KEY);
  } catch {
    /* storage unavailable */
  }
  const lang = choice ?? browserLanguage();
  void i18n.changeLanguage(lang);
  document.documentElement.lang = lang;
}

const initial = storedLanguage() ?? browserLanguage();
document.documentElement.lang = initial;

void i18n.use(initReactI18next).init({
  resources: { en: { translation: en }, ru: { translation: ru } },
  lng: initial,
  fallbackLng: 'en',
  interpolation: { escapeValue: false },
});

export default i18n;
