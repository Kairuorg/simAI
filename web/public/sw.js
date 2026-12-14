/*
 * SimAI service worker: Web Push only (Phase 6.3).
 * It caches nothing and never sees API traffic. A push carries an id, a title and an
 * in-app path; the notification opens SimAI, where the details are loaded after login.
 */
"use strict";

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

// Only same-origin paths ("/x"), never "//host" or "/\host" or absolute URLs.
function safeLink(link) {
  if (typeof link !== "string" || !link.startsWith("/")) return "/notifications";
  if (link.startsWith("//") || link.includes("\\")) return "/notifications";
  return link;
}

self.addEventListener("push", (event) => {
  let data;
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = {};
  }
  const title = typeof data.title === "string" && data.title ? data.title.slice(0, 200) : "SimAI";
  const options = {
    tag: typeof data.id === "string" ? data.id.slice(0, 64) : undefined,
    data: { link: safeLink(data.link) },
    icon: "/icon.svg",
  };
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const link = safeLink(event.notification.data && event.notification.data.link);
  const url = new URL(link, self.location.origin);
  event.waitUntil(
    (async () => {
      const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      for (const client of windows) {
        if (new URL(client.url).origin === url.origin && "focus" in client) {
          await client.focus();
          if ("navigate" in client) await client.navigate(url.href).catch(() => undefined);
          return;
        }
      }
      await self.clients.openWindow(url.href);
    })(),
  );
});
