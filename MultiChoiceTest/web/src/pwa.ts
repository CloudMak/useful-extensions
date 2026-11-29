import { registerSW } from 'virtual:pwa-register';

/** Registers the service worker; new versions activate automatically and are checked hourly. */
export function registerServiceWorker() {
  if (!('serviceWorker' in navigator)) return;
  registerSW({
    immediate: true,
    onRegisteredSW(_url, registration) {
      if (registration) setInterval(() => void registration.update().catch(() => undefined), 60 * 60 * 1000);
    },
  });
}
