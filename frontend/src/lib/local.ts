"use client";

import { useSyncExternalStore } from "react";

/**
 * A value kept in localStorage and shared by every component that reads it (and every tab:
 * the `storage` event keeps them in step). The server snapshot is the fallback, so the first
 * client render matches the server and the stored value arrives right after hydration.
 *
 * localStorage can be missing, full or throw (private mode, quota, sandboxed frames): reads fall
 * back, writes report failure and the in-memory value still updates for this page.
 */
export interface LocalStore<T> {
  get(): T;
  set(value: T): boolean;
  subscribe(listener: () => void): () => void;
  fallback: T;
}

export function localStore<T>(key: string, fallback: T, accept: (raw: unknown) => T | null = (v) => v as T): LocalStore<T> {
  let cache: T | undefined;
  const listeners = new Set<() => void>();
  const notify = () => listeners.forEach((l) => l());
  return {
    fallback,
    get() {
      if (cache !== undefined) return cache;
      try {
        const raw = localStorage.getItem(key);
        cache = raw ? (accept(JSON.parse(raw)) ?? fallback) : fallback;
      } catch {
        cache = fallback;
      }
      return cache;
    },
    set(value) {
      cache = value;
      let ok = true;
      try {
        localStorage.setItem(key, JSON.stringify(value));
      } catch {
        ok = false;
      }
      notify();
      return ok;
    },
    subscribe(listener) {
      listeners.add(listener);
      const onStorage = (e: StorageEvent) => {
        if (e.key === key) {
          cache = undefined;
          listener();
        }
      };
      addEventListener("storage", onStorage);
      return () => {
        listeners.delete(listener);
        removeEventListener("storage", onStorage);
      };
    },
  };
}

export function useLocal<T>(store: LocalStore<T>): T {
  return useSyncExternalStore(store.subscribe, store.get, () => store.fallback);
}
