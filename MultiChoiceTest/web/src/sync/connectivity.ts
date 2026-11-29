import { useSyncExternalStore } from 'react';

/**
 * "Online" means the browser has a network AND the last request to our server did not fail with a
 * network error. navigator.onLine alone is not reliable on iOS.
 */
let browserOnline = typeof navigator === 'undefined' || navigator.onLine !== false;
let reachable = true;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

export function setReachable(value: boolean) {
  if (reachable !== value) {
    reachable = value;
    emit();
  }
}

export const isOnline = () => browserOnline && reachable;

if (typeof window !== 'undefined') {
  window.addEventListener('online', () => {
    browserOnline = true;
    reachable = true; // optimistic; the next request will tell
    emit();
  });
  window.addEventListener('offline', () => {
    browserOnline = false;
    emit();
  });
}

export function subscribeOnline(l: () => void) {
  listeners.add(l);
  return () => {
    listeners.delete(l);
  };
}

export const useOnline = () => useSyncExternalStore(subscribeOnline, isOnline, () => true);
