// Custom Service Worker combining PWA caching and push notifications

const CACHE_VERSION = "1.0.0";
const CACHE_NAME = "page-goblin-v" + CACHE_VERSION;
const OFFLINE_URL = "/offline/";

// Files to cache for offline support
const filesToCache = [
    OFFLINE_URL,
    "/static/images/pwa-icon-192.png",
    "/static/images/pwa-icon-512.png",
    "/static/images/logo-icon.png",
    "/static/src/output.css",
];

// ==================== PWA Caching ====================

// Cache essential files on install
self.addEventListener("install", (event) => {
    self.skipWaiting();
    event.waitUntil(
        caches.open(CACHE_NAME).then((cache) => {
            // Cache each file individually to prevent one failure from breaking install
            return Promise.all(
                filesToCache.map((url) =>
                    cache.add(url).catch((err) => {
                        console.warn("Failed to cache:", url, err);
                    })
                )
            );
        })
    );
});

// Clear old caches on activate
self.addEventListener("activate", (event) => {
    event.waitUntil(
        Promise.all([
            // Clear old caches
            caches.keys().then((cacheNames) => {
                return Promise.all(
                    cacheNames
                        .filter((cacheName) => cacheName.startsWith("page-goblin-"))
                        .filter((cacheName) => cacheName !== CACHE_NAME)
                        .map((cacheName) => caches.delete(cacheName))
                );
            }),
            // Take control of all clients immediately
            self.clients.claim(),
        ])
    );
});

// Network-first strategy with offline fallback
self.addEventListener("fetch", (event) => {
    // Skip non-GET requests and browser extensions
    if (event.request.method !== "GET" || event.request.url.startsWith("chrome-extension://")) {
        return;
    }

    event.respondWith(
        // Use a timeout for navigation requests to avoid showing offline page on slow networks
        Promise.race([
            fetch(event.request),
            new Promise((_, reject) => {
                // Only timeout navigation requests after 10 seconds
                if (event.request.mode === "navigate") {
                    setTimeout(() => reject(new Error("Network timeout")), 10000);
                }
            }),
        ])
            .then((response) => {
                // Cache successful responses for static assets
                if (response.ok && event.request.url.includes("/static/")) {
                    const responseClone = response.clone();
                    caches.open(CACHE_NAME).then((cache) => {
                        cache.put(event.request, responseClone);
                    });
                }
                return response;
            })
            .catch(() => {
                // Try to serve from cache, fallback to offline page
                return caches.match(event.request).then((cachedResponse) => {
                    if (cachedResponse) {
                        return cachedResponse;
                    }
                    // For navigation requests, show offline page
                    if (event.request.mode === "navigate") {
                        return caches.match(OFFLINE_URL);
                    }
                    return new Response("Offline", { status: 503 });
                });
            })
    );
});

// ==================== Push Notifications ====================

// Handle incoming push notifications
self.addEventListener("push", (event) => {
    let payload = event.data
        ? event.data.text()
        : '{"head": "Page Goblin", "body": "You have a new notification", "icon": ""}';

    let data;
    try {
        data = JSON.parse(payload);
    } catch (e) {
        data = { head: "Page Goblin", body: payload, icon: "" };
    }

    const head = data.head || "Page Goblin";
    const body = data.body || "";
    const icon = data.icon || "/static/images/pwa-icon-192.png";
    const url = data.url || self.location.origin;

    event.waitUntil(
        self.registration.showNotification(head, {
            body: body,
            icon: icon,
            badge: "/static/images/pwa-icon-192.png",
            data: { url: url },
        })
    );
});

// Handle notification clicks
self.addEventListener("notificationclick", (event) => {
    event.notification.close();

    event.waitUntil(
        self.clients
            .matchAll({ type: "window", includeUncontrolled: true })
            .then((clientList) => {
                const url = event.notification.data?.url || self.location.origin;

                // If a window is already open, focus it
                for (const client of clientList) {
                    if (client.url === url && "focus" in client) {
                        return client.focus();
                    }
                }

                // Otherwise, open a new window
                if (self.clients.openWindow) {
                    return self.clients.openWindow(url);
                }
            })
    );
});
