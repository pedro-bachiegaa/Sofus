"""Aviso de ônibus — "me avisa quando o Circular 4 estiver a 5 minutos".

Etapa 4 do plano (docs/ideias_servidor.md). Na hora do pedido, onibus.py
escolhe o ponto e o sentido como numa pergunta normal; daqui em diante uma
thread acompanha a viagem que dá pra pegar (id da viagem do Moovit),
consultando a cada 30 s, e avisa uma vez quando ela estiver a N minutos do
ponto. Sem número ("me avisa quando o ônibus estiver chegando") o aviso é
na hora de sair: caminhada até o ponto + 2 minutos de folga.

Quem avisa é quem recebeu o pedido: pelo celular, o servidor manda push e
grava no chat; pelo widget, ele fala. Os avisos ficam só em memória — se
o processo reiniciar, somem (duram no máximo 1 h de qualquer jeito).
"""

import re
import threading
import time

import onibus

INTERVALO = 30  # segundos entre consultas
DURACAO_MAXIMA = 60 * 60
FOLGA_SAIR = 2  # minutos além da caminhada, no aviso "hora de sair"
_FALHAS_MAXIMAS = 5

_AVISA = re.compile(r"\b(me\s+)?(avis[ae]|alert[ae]|chama)\b", re.IGNORECASE)
_MINUTOS = re.compile(r"\b(\d{1,2})\s*(min|minutos?)\b", re.IGNORECASE)
_CANCELA = re.compile(r"\b(cancel[ae]|par[ae]|esquece|desliga|tira)\b.*\bavis(o|ar)\b.*\b([oô]nibus|bus[aã]o|circular|c\s?\d)",
                      re.IGNORECASE)


_CONTINUACAO = re.compile(r"\b(ele|estiver|tiver|chegando|hora\s+de\s+sair)\b", re.IGNORECASE)


def pedido_de_aviso(texto: str) -> dict | None:
    """{"linha", "minutos" (None = hora de sair), "sentido"} ou None.
    Precisa de "avisa" + uma linha/ônibus: "me avisa quando o c4 estiver a
    5 min", "me avisa quando for hora de sair pro ônibus". Logo depois de
    uma pergunta de ônibus, vale também sem dizer a linha: "me avisa quando
    ele estiver a 4 minutos" — mas só com "ele/estiver/chegando/hora de
    sair", senão "me avisa em 5 minutos de tomar remédio" viraria ônibus."""
    if not _AVISA.search(texto) or _CANCELA.search(texto):
        return None
    sentido = onibus.sentido_pedido(texto)
    m = onibus._LINHA.search(texto)
    if m:
        linha = (m.group(2) or m.group(1)).strip()
    elif onibus._ONIBUS.search(texto):
        linha = onibus.LINHA_PADRAO
    elif _CONTINUACAO.search(texto) and onibus.consulta_recente():
        anterior = onibus.consulta_recente()
        linha, sentido = anterior["linha"], sentido or anterior["sentido"]
    else:
        return None
    minutos = _MINUTOS.search(texto)
    return {
        "linha": linha,
        "minutos": int(minutos.group(1)) if minutos else None,
        "sentido": sentido,
    }


def eh_cancelamento(texto: str) -> bool:
    return bool(_CANCELA.search(texto))


# ---------------------------------------------------------------------------
# Acompanhamento
# ---------------------------------------------------------------------------

class Aviso:
    """Um sentido de uma linha num ponto. checar() é a parte sem rede nem
    relógio (testável): recebe as chegadas daquele ponto e diz o que
    falar."""

    def __init__(self, opcao: dict, minutos: int | None):
        self.opcao = opcao
        self.limite = minutos if minutos is not None else opcao["minutos_a_pe"] + FOLGA_SAIR
        self.hora_de_sair = minutos is None
        alvo = opcao["alcancavel"][0] if opcao["alcancavel"] else None
        self.viagem = alvo["viagem"] if alvo else None
        self.terminado = False

    def _nome(self) -> str:
        l = self.opcao["linha"]
        sentido = onibus._sem_via(l["sentido"])
        return f"{l['nome']} sentido {sentido}" if sentido else l["nome"]

    def checar(self, chegadas: list[dict], agora: float) -> str | None:
        """Texto do aviso, ou None se ainda não é hora. Se a viagem
        acompanhada sumiu (passou ou foi cancelada), passa pra próxima que
        ainda dá tempo de pegar."""
        futuras = [c for c in chegadas if c["quando"] >= agora - 30]
        alvo = next((c for c in futuras if c.get("viagem") == self.viagem), None)
        if alvo is None:
            andar = self.opcao["minutos_a_pe"]
            alvo = next((c for c in futuras if (c["quando"] - agora) / 60 >= andar), None)
            if alvo is None:
                return None
            self.viagem = alvo.get("viagem")
        minutos = max(0, round((alvo["quando"] - agora) / 60))
        if minutos > self.limite:
            return None
        self.terminado = True
        ponto = self.opcao["ponto"]
        texto = f"O {self._nome()} está {'chegando' if minutos <= 1 else f'a {minutos} minutos'} do ponto {ponto}."
        if self.hora_de_sair:
            texto += f" Hora de sair: são {self.opcao['minutos_a_pe']} minutos a pé."
        if not alvo["tempo_real"]:
            texto += " (pela tabela)"
        return texto


_avisos: list[dict] = []  # {"avisos": [Aviso], "parar": Event}
_trava = threading.Lock()


def _acompanhar(avisos: list[Aviso], notificar, parar: threading.Event) -> None:
    inicio = time.time()
    falhas = 0
    while not parar.is_set() and time.time() - inicio < DURACAO_MAXIMA:
        try:
            for a in avisos:
                if a.terminado:
                    continue
                chegadas = onibus._chegadas(a.opcao["id_ponto"]).get(a.opcao["id_linha"], [])
                texto = a.checar(chegadas, time.time())
                if texto:
                    notificar(f"🚌 {a.opcao['linha']['nome']}", texto)
            falhas = 0
        except onibus.MoovitIndisponivel:
            falhas += 1
            if falhas >= _FALHAS_MAXIMAS:
                notificar("🚌 Ônibus", "Parei o aviso do ônibus: o Moovit não está respondendo.")
                break
        if all(a.terminado for a in avisos):
            break
        parar.wait(INTERVALO)
    else:
        if not parar.is_set() and not all(a.terminado for a in avisos):
            notificar("🚌 Ônibus", "O aviso do ônibus expirou (1 hora) sem chegar a hora.")
    with _trava:
        _avisos[:] = [x for x in _avisos if x["parar"] is not parar]


def criar(texto: str, lat: float | None, lon: float | None, notificar) -> str | None:
    """Entrada do chat/widget. None se não for pedido de aviso de ônibus.
    `notificar(titulo, texto)` é chamado da thread quando der a hora."""
    pedido = pedido_de_aviso(texto)
    if pedido is None:
        return None
    if lat is None or lon is None:
        casa = onibus._casa()
        if casa is None:
            return "Não sei onde você está: o celular não mandou a localização e não tenho a de casa configurada."
        lat, lon = casa
    try:
        r = onibus.consultar(pedido["linha"], lat, lon, casa=onibus._casa(), sentido=pedido["sentido"])
    except onibus.MoovitIndisponivel:
        return "Não consegui falar com o Moovit agora pra ver o ônibus."
    if not r["opcoes"]:
        return f"Não achei previsão do {pedido['linha']} perto de você pra avisar."

    avisos = [Aviso(o, pedido["minutos"]) for o in r["opcoes"][:2]]
    respostas, pendentes = [], []
    for a in avisos:
        imediato = a.checar(onibus._chegadas(a.opcao["id_ponto"]).get(a.opcao["id_linha"], []), time.time())
        if imediato:
            respostas.append(imediato)
        elif a.viagem is None:
            respostas.append(f"O {a._nome()} não tem mais nenhum ônibus que dê tempo de pegar.")
        else:
            pendentes.append(a)
            if a.hora_de_sair:
                respostas.append(f"Combinado: te aviso na hora de sair pro {a._nome()}, "
                                 f"no ponto {a.opcao['ponto']}.")
            else:
                respostas.append(f"Combinado: te aviso quando o {a._nome()} estiver a {a.limite} minutos "
                                 f"do ponto {a.opcao['ponto']}.")
    if pendentes:
        parar = threading.Event()
        with _trava:
            _avisos.append({"avisos": pendentes, "parar": parar})
        threading.Thread(target=_acompanhar, args=(pendentes, notificar, parar), daemon=True).start()
    return " ".join(respostas)


def cancelar(texto: str) -> str | None:
    if not eh_cancelamento(texto):
        return None
    with _trava:
        ativos = list(_avisos)
        _avisos.clear()
    for item in ativos:
        item["parar"].set()
    return "Cancelei o aviso do ônibus." if ativos else "Não tinha nenhum aviso de ônibus ligado."
