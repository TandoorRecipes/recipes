// These JavaScript module imports need to be bundled:
import {precacheAndRoute, cleanupOutdatedCaches} from 'workbox-precaching';
import {registerRoute, setCatchHandler} from 'workbox-routing';
import {CacheFirst, NetworkFirst, NetworkOnly, StaleWhileRevalidate} from 'workbox-strategies';
import {ExpirationPlugin} from 'workbox-expiration';
import {BackgroundSyncPlugin, Queue} from "workbox-background-sync";
import { clientsClaim } from 'workbox-core'



cleanupOutdatedCaches()

declare let self: ServiceWorkerGlobalScope
// The worker runs at the site root, but Vite emits relative precache URLs.
// Fetching them under the app root can redirect to login and mutate session cookies.
const assetBase = new URL(self.location.href).searchParams.get("assets")
const manifest = self.__WB_MANIFEST
// Old registrations and cross-origin CDNs can still use the runtime asset cache.
const entries = assetBase && new URL(assetBase).origin === self.location.origin
    ? manifest.map(entry => {
        const item = typeof entry === "string" ? {url: entry, revision: null} : entry
        return { ...item, url: new URL(item.url, assetBase).href }
    })
    : []
precacheAndRoute(entries)

self.skipWaiting()
clientsClaim()

const OFFLINE_CACHE_NAME = 'offline-html';
const scope = self.registration?.scope ? new URL(self.registration.scope).pathname : '/'
const OFFLINE_PAGE_URL = scope.endsWith('/') ? scope + 'offline/' : scope + '/offline/';

// allauth routes (login/signup pages, provider callback, headless API). Requests to these
// must be handled by the browser instead of the service worker: the provider callback
// answers with a redirect and sets the session cookie, and WebKit does not reliably persist
// cookies set by a redirect that was followed inside a service worker fetch(), which makes
// the first login after a service worker update fail on the signup/error page.
const AUTH_PATH_PREFIXES = ['accounts/', 'account/', '_allauth/']
    .map(path => scope.endsWith('/') ? scope + path : scope + '/' + path)
const isAuthRequest = (url: URL) => AUTH_PATH_PREFIXES.some(prefix => url.pathname.startsWith(prefix))

self.addEventListener('install', async (event) => {
    event.waitUntil(
        caches.open(OFFLINE_CACHE_NAME).then((cache) => cache.add(new Request(OFFLINE_PAGE_URL, {cache: "reload"})))
    );
});

// default handler if everything else fails
setCatchHandler(({event}) => {
    switch (event.request.destination) {
        case 'document':
            console.log('Triggered fallback HTML')
            return caches.open(OFFLINE_CACHE_NAME).then((cache) => cache.match(OFFLINE_PAGE_URL))
        default:
            console.log('Triggered response ERROR')
            return Response.error();
    }
});

registerRoute(
    ({request}) => request.destination === 'image',
    new CacheFirst({
        cacheName: 'images',
        plugins: [
            new ExpirationPlugin({
                maxEntries: 20,
            }),
        ],
    }),
);

registerRoute(
    ({request}) => (request.destination === 'script' || request.destination === 'style'),
    new NetworkFirst({
        cacheName: 'assets',
        plugins: [
            new ExpirationPlugin({
                maxEntries: 50,
                maxAgeSeconds: 60 * 60 * 24 * 7,
            }),
        ],
    })
)

registerRoute(
    new RegExp('jsreverse'),
    new StaleWhileRevalidate({
        cacheName: 'assets'
    })
)

registerRoute(
    new RegExp('jsi18n'),
    new StaleWhileRevalidate({
        cacheName: 'assets'
    })
)

registerRoute(
    new RegExp('api/recipe/([0-9]+)'),
    new NetworkFirst({
        cacheName: 'api-recipe',
        plugins: [
            new ExpirationPlugin({
                maxEntries: 50,
            }),
        ],
    })
)

const queue = new Queue('shopping-sync-queue', {
    maxRetentionTime: 7 * 24 * 60,
});

registerRoute(
    new RegExp('api/shopping-list-entry/([0-9]+)'),
    new NetworkOnly({
        plugins: [
            {
                fetchDidFail: async ({request}) => {
                    await queue.pushRequest({request});
                },
            }
        ],
    }),
    'PATCH'
)

addEventListener('message', (event) => {
    if (event.data.type === 'BGSYNC_REPLAY_REQUESTS') {
        queue.replayRequests().then((r) => {
            event.ports[0].postMessage('REPLAY_SUCCESS SW');
        }).catch((err) => {
            event.ports[0].postMessage('REPLAY_FAILURE');
        });
    }
    if (event.data.type === 'BGSYNC_COUNT_QUEUE') {
        queue.getAll().then((r) => {
            event.ports[0].postMessage(r.length);
        })
    }
});

registerRoute(
    new RegExp('api/*'),
    new NetworkFirst({
        cacheName: 'api',
        plugins: [
            new ExpirationPlugin({
                maxEntries: 50
            }),
        ],
    })
)

registerRoute(
    ({request, url}) => request.destination === 'document' && !isAuthRequest(url),
    new NetworkFirst({
        cacheName: 'html',
        plugins: [
            new ExpirationPlugin({
                maxAgeSeconds: 60 * 60 * 24 * 30,
                maxEntries: 50,
            }),
        ],
    })
)

