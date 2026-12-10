import { useLayoutEffect, useRef, useState } from "react";

const legacyKey = "orbit.perch.compact";

export function usePerchSize(userId?: number) {
  const [compact, setCompact] = useState(true);
  const temporary = useRef(new Map<number, boolean>());
  const key = `${legacyKey}.${userId}`;

  useLayoutEffect(() => {
    if (userId === undefined) {
      setCompact(true);
      return;
    }
    const load = () => {
      let value: string | null = null;
      try {
        const saved = localStorage.getItem(key);
        const old = localStorage.getItem(legacyKey);
        value = saved ?? old;
        if (old === "0" || old === "1") {
          // The previous device-wide value belongs to the first signed-in account after upgrade.
          if (saved === null) localStorage.setItem(key, old);
          localStorage.removeItem(legacyKey);
        }
      } catch {
        // Some browsers allow reading prior choices while blocking new writes.
      }
      setCompact(temporary.current.get(userId) ?? (value !== "0"));
    };
    load();
    const onStorage = (event: StorageEvent) => {
      if (event.key === key || event.key === null) load();
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [key, userId]);

  function change(next: boolean) {
    if (userId === undefined) return;
    setCompact(next);
    try {
      localStorage.setItem(key, next ? "1" : "0");
      temporary.current.delete(userId);
    } catch {
      temporary.current.set(userId, next);
    }
  }

  return [compact, change] as const;
}
