"""Envio de Web Push (VAPID) — avisa lembretes no celular com antecedência
mesmo com o app fechado, diferente do banner do /mobile (que só aparece
quando você abre o app). Exige HTTPS pra funcionar (a Push API do navegador
não registra service worker/subscription em origem HTTP não-localhost),
ver app.py e SERVIDOR_REMOTO_URL em widget.py.
"""

import json

from pywebpush import WebPushException, webpush

from config import VAPID_CLAIMS_EMAIL, VAPID_PRIVATE_KEY, VAPID_PUBLIC_KEY
from db import listar_subscriptions_push, remover_subscription_push


def push_configurado() -> bool:
    return bool(VAPID_PRIVATE_KEY and VAPID_PUBLIC_KEY)


def enviar_push(titulo: str, corpo: str, url: str = "/mobile") -> None:
    if not push_configurado():
        print("[push] VAPID_PRIVATE_KEY/VAPID_PUBLIC_KEY não configurados no .env — pulando envio.")
        return

    payload = json.dumps({"title": titulo, "body": corpo, "url": url})
    for sub in listar_subscriptions_push():
        try:
            webpush(
                subscription_info={
                    "endpoint": sub["endpoint"],
                    "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]},
                },
                data=payload,
                vapid_private_key=VAPID_PRIVATE_KEY,
                vapid_claims={"sub": f"mailto:{VAPID_CLAIMS_EMAIL}"},
            )
        except WebPushException as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status in (404, 410):
                remover_subscription_push(sub["endpoint"])  # inscrição expirou/revogada
            else:
                print(f"[push] falha ao enviar (status {status}): {exc}")
