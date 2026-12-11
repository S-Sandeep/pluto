import { useEffect, useState } from "react";

export const useUnexpiredItems = (items) => {
  const [now, setNow] = useState(Date.now);

  useEffect(() => {
    const currentTime = Date.now();
    const nextExpiry = items.reduce((nearest, item) => {
      const expiry = Date.parse(item.expires_at);
      return Number.isFinite(expiry) && expiry > now
        ? Math.min(nearest, expiry)
        : nearest;
    }, Infinity);

    if (!Number.isFinite(nextExpiry)) return undefined;

    const timeoutId = setTimeout(
      () => setNow(Date.now()),
      Math.max(0, nextExpiry - Date.now())
    );
    return () => clearTimeout(timeoutId);
  }, [items, now]);

  return items.filter((item) => {
    const expiry = Date.parse(item.expires_at);
    return !Number.isFinite(expiry) || expiry > now;
  });
};
