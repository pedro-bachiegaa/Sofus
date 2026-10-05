// Service worker do /mobile — só existe pra receber Web Push em segundo
// plano (mesmo com o app fechado/tela bloqueada) e abrir o app quando você
// toca na notificação. Sem cache/offline de propósito: o app depende de
// falar com o servidor do Sofos o tempo todo, então uma versão "offline"
// da página não serviria pra nada.

self.addEventListener("install", (event) => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("push", (event) => {
  let data = { title: "Sofos", body: "Você tem um lembrete.", url: "/mobile" };
  try {
    if (event.data) data = { ...data, ...event.data.json() };
  } catch {
    // payload sem JSON válido — mantém o texto padrão em vez de quebrar
  }

  event.waitUntil(
    self.registration.showNotification(data.title, {
      body: data.body,
      icon: "/static/mobile/icons/icon-192.png",
      badge: "/static/mobile/icons/icon-192.png",
      data: { url: data.url },
    })
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = event.notification.data?.url || "/mobile";

  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clientList) => {
      for (const client of clientList) {
        if (client.url.includes("/mobile") && "focus" in client) {
          // App já aberto: main.js troca de tela (ex: vídeo do alarme).
          client.postMessage({ tipo: "abrir", url });
          return client.focus();
        }
      }
      if (self.clients.openWindow) return self.clients.openWindow(url);
    })
  );
});
