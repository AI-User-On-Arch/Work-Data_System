/* Work Data service worker — PWA / offline v1 shell + read-only API cache. */
const VERSION = "v2";
const SHELL_CACHE = `workdata-shell-${VERSION}`;
const API_CACHE = `workdata-api-${VERSION}`;

const SHELL_ASSETS = [
  "/",
  "/styles.css",
  "/manifest.webmanifest",
  "/icon.svg",
  "/dist/api.js",
  "/dist/card.js",
  "/dist/dom.js",
  "/dist/format.js",
  "/dist/imageResize.js",
  "/dist/main.js",
  "/dist/offlineQueue.js",
  "/dist/qr.js",
  "/dist/state.js",
  "/dist/tags.js",
  "/dist/types.js",
  "/dist/views/adminContext.js",
  "/dist/views/assets.js",
  "/dist/views/ask.js",
  "/dist/views/audit.js",
  "/dist/views/changePassword.js",
  "/dist/views/config.js",
  "/dist/views/context.js",
  "/dist/views/detail.js",
  "/dist/views/fieldControls.js",
  "/dist/views/login.js",
  "/dist/views/newWork.js",
  "/dist/views/notificationSettings.js",
  "/dist/views/notifications.js",
  "/dist/views/now.js",
  "/dist/views/photos.js",
  "/dist/views/schedule.js",
  "/dist/views/teams.js",
  "/dist/views/types.js",
  "/dist/views/users.js",
  "/dist/views/work.js",
  "/dist/views/workers.js",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      .then((cache) => cache.addAll(SHELL_ASSETS))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter(
              (key) =>
                key.startsWith("workdata-") &&
                key !== SHELL_CACHE &&
                key !== API_CACHE,
            )
            .map((key) => caches.delete(key)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

function isCacheableApi(url) {
  if (url.origin !== self.location.origin) return false;
  const path = url.pathname;
  if (path.startsWith("/api/auth/")) return false;
  if (path.startsWith("/api/export/")) return false;
  if (path.startsWith("/api/attachments/")) return false;
  if (path === "/api/config" || path === "/api/types" || path === "/api/people") {
    return true;
  }
  if (path === "/api/admin/people" || path === "/api/admin/teams") return true;
  if (path.startsWith("/api/overview")) return true;
  if (path.startsWith("/api/items")) return true;
  if (path.startsWith("/api/recurrences")) return true;
  return false;
}

async function handleApi(request) {
  const cache = await caches.open(API_CACHE);
  if (self.navigator && self.navigator.onLine === false) {
    const cached = await cache.match(request);
    if (cached) return cached;
  }
  try {
    const response = await fetch(request);
    if (response && response.ok) {
      await cache.put(request, response.clone());
    }
    return response;
  } catch (err) {
    const cached = await cache.match(request);
    if (cached) return cached;
    return new Response(
      JSON.stringify({ detail: "Offline and no saved data for this view." }),
      {
        status: 503,
        headers: { "Content-Type": "application/json" },
      },
    );
  }
}

async function handleNetworkFirst(request) {
  const cache = await caches.open(SHELL_CACHE);
  try {
    const response = await fetch(request);
    if (response && response.ok) {
      await cache.put(request, response.clone());
    }
    return response;
  } catch (err) {
    const cached =
      (await cache.match(request)) ||
      (request.mode === "navigate" ? await cache.match("/") : undefined);
    if (cached) return cached;
    if (request.mode === "navigate") {
      return new Response("Offline and no saved app shell.", {
        status: 503,
        headers: { "Content-Type": "text/plain; charset=utf-8" },
      });
    }
    return new Response("", { status: 503 });
  }
}

async function handleNavigation(request) {
  const cache = await caches.open(SHELL_CACHE);
  try {
    const response = await fetch(request);
    if (response && response.ok) {
      await cache.put("/", response.clone());
      await cache.put(request, response.clone());
    }
    return response;
  } catch (err) {
    const cached = (await cache.match("/")) || (await cache.match(request));
    if (cached) return cached;
    return new Response("Offline and no saved app shell.", {
      status: 503,
      headers: { "Content-Type": "text/plain; charset=utf-8" },
    });
  }
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) {
    if (isCacheableApi(url)) event.respondWith(handleApi(request));
    return;
  }
  if (request.mode === "navigate") {
    event.respondWith(handleNavigation(request));
    return;
  }
  if (
    url.pathname === "/styles.css" ||
    url.pathname === "/manifest.webmanifest" ||
    url.pathname === "/icon.svg" ||
    url.pathname.startsWith("/dist/")
  ) {
    event.respondWith(handleNetworkFirst(request));
  }
});
