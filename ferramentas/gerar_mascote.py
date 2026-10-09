"""Gera os sprites do mascote (assets/mascot/) a partir da folha de arte
da capivara (JPEG, fundo preto, grade 6x3 + linha de miniaturas).

    python ferramentas/gerar_mascote.py "<folha.jpeg>" ["<perseguicao.jpeg>" ["<carinho.jpeg>"]]
    python ferramentas/gerar_mascote.py --ouvir-falar "<ouvindo.jpeg>" "<falando.jpeg>"
    python ferramentas/gerar_mascote.py --processando "<processando.jpeg>"

A segunda imagem (opcional) é a da capivara policial — vira o estado
"dragging", usado enquanto o mascote é arrastado (gerar_perseguicao). A
terceira é a folha de reações a carinho (gerar_carinho). "listening" e
"speaking" vêm de artes próprias (gerar_ouvir_falar), não da folha.

Pra cada estado escreve em assets/mascot/<estado>/:
    0.png          capivara inteira (fallback / prévia)
    corpo.png      só o corpo, sem os enfeites
    corpo_olhos_fechados.png   (quando achou os olhos) — pra piscar
    deco_N.png     cada enfeite solto (balão, zZz, gota, coração...)
    camadas.json   posição de cada camada + qual animação ela usa
O mascote.py anima as camadas; sem camadas.json, usa os PNGs numerados
como quadros, como antes.
"""

import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from scipy import ndimage

DESTINO = Path(__file__).resolve().parent.parent / "assets" / "mascot"
LIMITES_LINHA = [355, 650, 905]  # y de corte entre as 3 linhas grandes
PAD = 6

# estado -> célula (linha, coluna) da folha
ESTADOS = {
    "idle": (0, 0),
    "thinking": (0, 3),
    "working": (0, 2),
    "waiting": (0, 4),
    "success": (2, 3),
    "error": (1, 4),
    "sleeping": (1, 0),
    "long": (2, 0),
    # "listening" e "speaking" vêm de artes próprias: gerar_ouvir_falar.
    "studying": (1, 2),   # livro
    "morning": (1, 1),    # café
    "mobile": (2, 2),     # tablet
    "confused": (1, 3),   # interrogação
    "alert": (2, 4),      # "!" vermelho
    "blocked": (1, 5),    # brava
    "excited": (0, 5),    # animada
}


def _celula(cy, cx, largura):
    # O coração da capivara piscando (linha 0, coluna 1) fica em cima da
    # divisa com a coluna 2 — pelo centro ele cairia na do notebook.
    if cy < 170 and 480 < cx < 560:
        return 0, 1
    for r, lim in enumerate(LIMITES_LINHA):
        if cy < lim:
            return r, int(cx // (largura / 6))
    return None


def _tipo_enfeite(rgb, mascara):
    """Classifica o enfeite pela cor média — decide a animação dele."""
    r, g, b = rgb[mascara].mean(axis=0)
    # Fração de pixel quase branco: o balão tem contorno e pontinhos
    # escuros, então a média sozinha o confunde com a espiral.
    if (rgb[mascara].min(axis=1) > 200).mean() > 0.35:
        return "branco"     # balão de pensamento
    if b > r + 25 and b > g:
        return "azul"       # gota de suor, zZz
    if r > 150 and g > 120 and b < 110:
        return "amarelo"    # tracinhos de "!", lâmpada
    # Coração tem vermelho forte (~235); os risquinhos de balanço da folha
    # de carinho são marrom-avermelhados (~170) e não podem "subir" como
    # coração.
    if r > 200 and g < 110:
        return "vermelho"   # coração
    if g > r + 20:
        return "verde"      # check
    return "escuro"         # espiral, "?"


# Só as de olho aberto e redondo — sucesso/falando/dormindo/erro já estão
# de olho fechado na arte; long/listening têm olho "bravo" meio fechado e
# o fone confunde o detector (conferido visualmente).
COM_PISCADA = {"idle", "thinking", "working", "waiting", "studying", "mobile", "confused", "alert"}

ANIMACAO_POR_ESTADO = {
    # estado: {tipo de enfeite: animação}
    "thinking": {"branco": "pontos"},
    "sleeping": {"azul": "flutuar"},
    "waiting": {"amarelo": "piscar"},
    "working": {"amarelo": "piscar"},
    "success": {"verde": "pop"},
    "error": {"escuro": "girar", "azul": "cair"},
    "speaking": {"vermelho": "flutuar"},
    "confused": {"escuro": "pop"},
    "alert": {"vermelho": "pop"},
    "blocked": {"vermelho": "piscar", "escuro": "piscar"},  # a marca de raiva é um vermelho fechado
    "excited": {"amarelo": "piscar"},
}


def _alpha_suave(lum, mascara):
    interior = ndimage.binary_erosion(mascara, iterations=2)
    bruto = np.clip((lum - 20) / 40, 0, 1)
    a = np.where(interior, 1.0, np.where(mascara, bruto, 0.0))
    a = np.asarray(Image.fromarray((a * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.7)))
    return a.astype(np.float32) / 255


def _rgba(img, a):
    # Desfaz o "halo" escuro: a borda foi misturada com preto no JPEG.
    rgb = np.where(a[..., None] > 0.05, np.clip(img / np.maximum(a[..., None], 0.35), 0, 255), img)
    return Image.fromarray(np.dstack([rgb, a * 255]).astype(np.uint8), "RGBA")


def _olhos(corpo: Image.Image):
    """Acha os olhos (bolinhas pretas pequenas na metade de cima do
    corpo). Devolve [(x0, y0, x1, y1), ...] ou [] se não achar 2."""
    arr = np.asarray(corpo).astype(np.float32)
    lum = arr[..., :3].max(axis=2)
    visivel = arr[..., 3] > 200
    h = arr.shape[0]
    preto = (lum < 42) & visivel
    preto[int(h * 0.55):] = False  # olho fica na metade de cima
    rot, n = ndimage.label(preto)
    candidatos = []
    for i, fatia in enumerate(ndimage.find_objects(rot), start=1):
        area = int((rot[fatia] == i).sum())
        alt, larg = fatia[0].stop - fatia[0].start, fatia[1].stop - fatia[1].start
        if 12 <= area <= 260 and 0.5 <= alt / larg <= 2.2:
            candidatos.append((fatia[1].start, fatia[0].start, fatia[1].stop, fatia[0].stop))
    # A arte é 3D e meio de lado: um olho sai bem maior que o outro e,
    # com a cabeça inclinada, em alturas diferentes — pega os 2 maiores.
    candidatos.sort(key=lambda c: -(c[2] - c[0]) * (c[3] - c[1]))
    if len(candidatos) < 2:
        return []
    a, b = candidatos[:2]
    if abs((a[1] + a[3]) - (b[1] + b[3])) / 2 > 0.2 * h:
        return []
    return [a, b]


def _fechar_olhos(corpo: Image.Image, olhos):
    img = corpo.copy()
    arr = np.asarray(img).astype(np.float32)
    desenho = ImageDraw.Draw(img)
    for x0, y0, x1, y1 in olhos:
        # Cor do pelo em volta do olho (anel logo fora dele).
        anel = arr[max(0, y0 - 5):y1 + 5, max(0, x0 - 5):x1 + 5]
        lum = anel[..., :3].max(axis=2)
        pelo = anel[(lum > 90) & (anel[..., 3] > 200)][:, :3]
        cor = tuple(int(c) for c in np.median(pelo, axis=0)) if len(pelo) else (190, 110, 60)
        desenho.ellipse((x0 - 2, y0 - 2, x1 + 2, y1 + 2), fill=cor + (255,))
        meio = (y0 + y1) / 2 + 1
        espessura = max(2, round((y1 - y0) / 3))
        desenho.arc((x0 - 1, meio - (y1 - y0) / 2, x1 + 1, meio + (y1 - y0) / 2), 20, 160,
                    fill=(40, 26, 20, 255), width=espessura)
    return img


def main(origem: Path):
    img = np.asarray(Image.open(origem).convert("RGB")).astype(np.float32)
    h, w, _ = img.shape
    lum = img.max(axis=2)

    # Fundo = região escura conectada às bordas (protege partes escuras
    # internas, tipo a tela do notebook, que não tocam a borda).
    rot_escuro, _ = ndimage.label(lum < 34)
    borda = np.unique(np.concatenate([rot_escuro[0], rot_escuro[-1], rot_escuro[:, 0], rot_escuro[:, -1]]))
    frente = ~np.isin(rot_escuro, borda[borda > 0])

    rot, n = ndimage.label(frente)
    tamanhos = ndimage.sum(frente, rot, range(1, n + 1))
    centros = ndimage.center_of_mass(frente, rot, range(1, n + 1))
    grupos = {}
    for i, (tam, (cy, cx)) in enumerate(zip(tamanhos, centros), start=1):
        if tam >= 40 and (c := _celula(cy, cx, w)) is not None:
            grupos.setdefault(c, []).append((i, int(tam)))

    for estado, celula in ESTADOS.items():
        pecas = sorted(grupos[celula], key=lambda p: -p[1])
        tudo = ndimage.binary_fill_holes(np.isin(rot, [i for i, _ in pecas]))
        ys, xs = np.where(tudo)
        y0, x0 = max(0, ys.min() - PAD), max(0, xs.min() - PAD)
        y1, x1 = min(h, ys.max() + 1 + PAD), min(w, xs.max() + 1 + PAD)
        corte = (slice(y0, y1), slice(x0, x1))

        pasta = DESTINO / estado
        pasta.mkdir(parents=True, exist_ok=True)
        for velho in pasta.glob("*.png"):
            velho.unlink()

        _rgba(img[corte], _alpha_suave(lum[corte], tudo[corte])).save(pasta / "0.png")

        # Corpo = maior pedaço; o resto são enfeites soltos.
        corpo_m = ndimage.binary_fill_holes(rot == pecas[0][0])[corte]
        corpo = _rgba(img[corte], _alpha_suave(lum[corte], corpo_m))
        corpo.save(pasta / "corpo.png")
        camadas = {"largura": int(x1 - x0), "altura": int(y1 - y0), "corpo": "corpo.png", "enfeites": []}

        olhos = _olhos(corpo) if estado in COM_PISCADA else []
        if olhos:
            _fechar_olhos(corpo, olhos).save(pasta / "corpo_olhos_fechados.png")
            camadas["corpo_olhos_fechados"] = "corpo_olhos_fechados.png"

        animacoes = ANIMACAO_POR_ESTADO.get(estado, {})
        for n_deco, (i, _) in enumerate(pecas[1:]):
            m = ndimage.binary_fill_holes(rot == i)
            ys, xs = np.where(m)
            dy0, dx0 = max(0, ys.min() - 3), max(0, xs.min() - 3)
            dy1, dx1 = min(h, ys.max() + 4), min(w, xs.max() + 4)
            dc = (slice(dy0, dy1), slice(dx0, dx1))
            arquivo = f"deco_{n_deco}.png"
            _rgba(img[dc], _alpha_suave(lum[dc], m[dc])).save(pasta / arquivo)
            tipo = _tipo_enfeite(img, m)
            camadas["enfeites"].append({
                "arquivo": arquivo, "x": int(dx0 - x0), "y": int(dy0 - y0), "tipo": tipo,
                "animacao": animacoes.get(tipo, "parado"),
            })

        (pasta / "camadas.json").write_text(json.dumps(camadas, indent=2), encoding="utf-8")
        tipos = ", ".join(f"{e['tipo']}→{e['animacao']}" for e in camadas["enfeites"]) or "-"
        print(f"{estado:10} olhos={'sim' if olhos else 'não':3}  enfeites: {tipos}")


def _frente_sem_xadrez(img: np.ndarray) -> np.ndarray:
    """Máscara do que é desenho numa arte com fundo xadrez FALSO (o xadrez
    de "transparente" desenhado dentro do JPEG, com uns riscos brancos por
    cima): sai por cor — cinza neutro e claro ligado às bordas. Poeira,
    corações e balões não confundem: são coloridos ou ficam presos dentro
    de um contorno."""
    lum = img.max(axis=2)
    sat = lum - img.min(axis=2)
    rot_n, _ = ndimage.label((sat < 16) & (lum > 180))
    borda = np.unique(np.concatenate([rot_n[0], rot_n[-1], rot_n[:, 0], rot_n[:, -1]]))
    return ~np.isin(rot_n, borda[borda > 0])


def _alpha_xadrez(m: np.ndarray) -> np.ndarray:
    interior = ndimage.binary_erosion(m, iterations=1)
    a = np.where(interior, 1.0, np.where(m, 0.6, 0.0))
    a = np.asarray(Image.fromarray((a * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.6)))
    return a.astype(np.float32) / 255


def _recortar_xadrez(img: np.ndarray, m: np.ndarray, origem: tuple[int, int], margem: int = 3):
    """Peça da máscara `m` como RGBA, mais a posição dela relativa a
    `origem` (x, y) e a caixa absoluta (x0, y0, x1, y1)."""
    h, w, _ = img.shape
    ys, xs = np.where(m)
    cy0, cx0 = max(0, ys.min() - margem), max(0, xs.min() - margem)
    cy1, cx1 = min(h, ys.max() + 1 + margem), min(w, xs.max() + 1 + margem)
    c = (slice(cy0, cy1), slice(cx0, cx1))
    rgba = np.dstack([img[c], _alpha_xadrez(m[c]) * 255]).astype(np.uint8)
    return Image.fromarray(rgba, "RGBA"), int(cx0 - origem[0]), int(cy0 - origem[1]), (cx0, cy0, cx1, cy1)


def gerar_perseguicao(origem: Path):
    """Estado "dragging" (mascote sendo arrastado) a partir da arte da
    capivara policial correndo atrás da capivara com a tartaruguinha.

    A imagem tem um fundo xadrez FALSO (desenhado no JPEG) com uns riscos
    brancos — sai por cor: cinza neutro e claro ligado às bordas. A
    poeira é bege (saturação ~40), não confunde.

    A fugitiva é o corpo; o policial e os enfeites viram camadas com
    "grupo" (policial/fugitiva) pra poeira e riscos acompanharem quem os
    soltou. "referencia" é a caixa da fugitiva: o mascote dimensiona e
    centraliza por ela, e a cena se estende pra trás (o policial)."""
    img = np.asarray(Image.open(origem).convert("RGB")).astype(np.float32)
    h, w, _ = img.shape
    frente = _frente_sem_xadrez(img)

    rot, n = ndimage.label(frente)
    tamanhos = ndimage.sum(frente, rot, range(1, n + 1))
    centros = ndimage.center_of_mass(frente, rot, range(1, n + 1))
    pecas = [(i, int(t), cx) for i, (t, (cy, cx)) in enumerate(zip(tamanhos, centros), start=1) if t >= 60]

    grupos = {"policial": [], "fugitiva": []}
    for i, tam, cx in pecas:
        grupos["policial" if cx < w * 0.42 else "fugitiva"].append((i, tam))
    for g in grupos.values():
        g.sort(key=lambda p: -p[1])

    todos = np.isin(rot, [i for i, _, _ in pecas])
    ys, xs = np.where(todos)
    y0, x0 = max(0, ys.min() - PAD), max(0, xs.min() - PAD)
    y1, x1 = min(h, ys.max() + 1 + PAD), min(w, xs.max() + 1 + PAD)

    alpha = _alpha_xadrez

    def recortar(m, margem=3):
        return _recortar_xadrez(img, m, (x0, y0), margem)

    pasta = DESTINO / "dragging"
    pasta.mkdir(parents=True, exist_ok=True)
    for velho in pasta.glob("*.png"):
        velho.unlink()

    tudo_c = (slice(y0, y1), slice(x0, x1))
    Image.fromarray(np.dstack([img[tudo_c], alpha(todos[tudo_c]) * 255]).astype(np.uint8), "RGBA").save(pasta / "0.png")

    corpo_m = ndimage.binary_fill_holes(rot == grupos["fugitiva"][0][0])
    corpo, _, _, (bx0, by0, bx1, by1) = recortar(corpo_m, margem=0)
    # O corpo vai na tela inteira da cena (posição 0,0 = canto da cena).
    tela_corpo = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
    tela_corpo.alpha_composite(corpo, (int(bx0 - x0), int(by0 - y0)))
    tela_corpo.save(pasta / "corpo.png")

    camadas = {
        "largura": int(x1 - x0), "altura": int(y1 - y0), "corpo": "corpo.png",
        "referencia": [int(bx0 - x0), int(by0 - y0), int(bx1 - x0), int(by1 - y0)],
        "enfeites": [],
    }
    n_deco = 0
    for grupo, lista in (("policial", grupos["policial"]), ("fugitiva", grupos["fugitiva"][1:])):
        for k, (i, _) in enumerate(lista):
            m = ndimage.binary_fill_holes(rot == i)
            peca, px, py, _ = recortar(m)
            if grupo == "policial" and k == 0:
                animacao = "parado"  # o corpo do policial: mexe junto com o grupo
            else:
                tipo = _tipo_enfeite(img, m)
                animacao = {"azul": "gotas", "branco": "poeira"}.get(tipo, "riscos")
            arquivo = f"deco_{n_deco}.png"
            peca.save(pasta / arquivo)
            camadas["enfeites"].append({"arquivo": arquivo, "x": px, "y": py, "grupo": grupo, "animacao": animacao})
            n_deco += 1

    (pasta / "camadas.json").write_text(json.dumps(camadas, indent=2), encoding="utf-8")
    resumo = ", ".join(f"{e['grupo']}:{e['animacao']}" for e in camadas["enfeites"])
    print(f"dragging   cena {x1 - x0}x{y1 - y0}  enfeites: {resumo}")


# Folha de carinho (15 poses, 5x3, sem cursor desenhado): (linha, coluna)
# -> (nível, nome da pose). A (0, 0) é a capivara normal — fica de fora,
# o nível 0 é o idle de sempre. Progressão guiada pela segunda folha do
# Pedro (a numerada, com cursor — só referência, não vira asset).
POSES_CARINHO = {
    (0, 1): ("level_1", "piscadinha"),
    (1, 0): ("level_1", "cabeca_inclinada"),
    (2, 0): ("level_1", "acompanhando"),
    (0, 2): ("level_2", "feliz_balancando"),
    (0, 4): ("level_2", "aconchego"),
    (2, 1): ("level_2", "abraco"),
    (2, 3): ("level_2", "carinho_na_tartaruga"),
    (0, 3): ("level_3", "abraco_coracoes"),
    (1, 3): ("level_3", "deitada_abracada"),
    (1, 4): ("level_3", "pedindo_mais"),
    (1, 1): ("special", "levanta_tartaruga"),
    (1, 2): ("special", "rolando"),
    (2, 2): ("special", "derretida"),
    (2, 4): ("special", "rolando_com_tartaruga"),
}
ANIMACAO_CARINHO = {"vermelho": "flutuar", "amarelo": "piscar", "branco": "pop", "escuro": "tremer"}


def gerar_carinho(origem: Path):
    """Poses das reações a carinho (ver carinho.py) em
    assets/mascot/affection/<nível>/<pose>/, no mesmo formato em camadas
    dos estados: corpo + enfeites (corações sobem, risquinhos de balanço
    tremem, estrelinhas piscam).

    Os enfeites dessa folha ficam bem na divisa entre poses vizinhas
    (os risquinhos da capivara rolando encostam na que levanta a
    tartaruga), então cada um vai pra capivara MAIS PRÓXIMA pelos pixels,
    não pela célula da grade."""
    img = np.asarray(Image.open(origem).convert("RGB")).astype(np.float32)
    h, w, _ = img.shape
    rot, n = ndimage.label(_frente_sem_xadrez(img))
    tamanhos = ndimage.sum(np.ones_like(rot), rot, range(1, n + 1))
    centros = ndimage.center_of_mass(np.ones_like(rot), rot, range(1, n + 1))

    # Corpos = as 15 maiores peças; o resto (>= 40 px) são enfeites.
    ordem = np.argsort(-tamanhos)
    corpos = [int(i) + 1 for i in ordem[:15]]
    enfeites = [int(i) + 1 for i in ordem[15:] if tamanhos[i] >= 40]

    # Linha/coluna de cada corpo pelo centro (3 faixas de altura, 5 colunas).
    def celula(i):
        cy, cx = centros[i - 1]
        return int(cy // (h / 3)), int(cx // (w / 5))

    distancias = {c: ndimage.distance_transform_edt(rot != c) for c in corpos}
    dono = {c: [] for c in corpos}
    for e in enfeites:
        m = rot == e
        dono[min(corpos, key=lambda c: distancias[c][m].min())].append(e)

    destino = DESTINO / "affection"
    for corpo in corpos:
        pose = POSES_CARINHO.get(celula(corpo))
        if pose is None:
            continue
        nivel, nome = pose
        pecas = [corpo] + dono[corpo]
        tudo = ndimage.binary_fill_holes(np.isin(rot, pecas))
        ys, xs = np.where(tudo)
        y0, x0 = max(0, ys.min() - PAD), max(0, xs.min() - PAD)
        y1, x1 = min(h, ys.max() + 1 + PAD), min(w, xs.max() + 1 + PAD)

        pasta = destino / nivel / nome
        pasta.mkdir(parents=True, exist_ok=True)
        for velho in pasta.glob("*.png"):
            velho.unlink()
        c = (slice(y0, y1), slice(x0, x1))
        Image.fromarray(np.dstack([img[c], _alpha_xadrez(tudo[c]) * 255]).astype(np.uint8), "RGBA").save(pasta / "0.png")

        corpo_m = ndimage.binary_fill_holes(rot == corpo)
        peca, px, py, _ = _recortar_xadrez(img, corpo_m, (x0, y0), margem=0)
        tela = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
        tela.alpha_composite(peca, (px, py))
        tela.save(pasta / "corpo.png")

        camadas = {"largura": int(x1 - x0), "altura": int(y1 - y0), "corpo": "corpo.png", "enfeites": []}
        for k, e in enumerate(dono[corpo]):
            m = ndimage.binary_fill_holes(rot == e)
            peca, px, py, _ = _recortar_xadrez(img, m, (x0, y0))
            arquivo = f"deco_{k}.png"
            peca.save(pasta / arquivo)
            tipo = _tipo_enfeite(img, m)
            camadas["enfeites"].append({
                "arquivo": arquivo, "x": px, "y": py, "tipo": tipo, "animacao": ANIMACAO_CARINHO.get(tipo, "parado"),
            })
        (pasta / "camadas.json").write_text(json.dumps(camadas, indent=2), encoding="utf-8")
        resumo = ", ".join(f"{e['tipo']}→{e['animacao']}" for e in camadas["enfeites"]) or "-"
        print(f"{nivel}/{nome:22} {x1 - x0}x{y1 - y0}  enfeites: {resumo}")


# Artes próprias de ouvir/falar (capivara de fone apontando o microfone pro
# usuário / no cenário de podcast). Coordenadas na imagem ORIGINAL; viram
# coordenadas do recorte no camadas.json.
#   escala: o mascote mede o lado maior da cena por lado*escala — são cenas
#           largas, e com 1 a capivara ficaria pequena perto dos outros estados.
#   deformacoes: regiões do corpo que o mascote.py mexe de leve, sem quadro
#           novo (cabeça balançando, microfone reagindo à voz, pata
#           gesticulando); "movimento" é o nome da função lá.
OUVIR_FALAR = {
    "listening": {
        "escala": 1.45,
        "olho": [746, 440, 784, 486],  # só um olho aparece (3/4); o detector achava parte do fone
        "enfeites": "nivel",  # tracinhos acendem com o volume do microfone
        "deformacoes": [
            {"centro": [810, 440], "raio": 230, "pivo": [800, 690], "movimento": "cabeca_ouvindo"},
            {"centro": [470, 500], "raio": 150, "pivo": [620, 560], "movimento": "microfone_ouvindo"},
        ],
    },
    "speaking": {
        "escala": 1.45,
        "olho": [579, 377, 616, 421],
        "enfeites": "nivel",  # tracinhos pulsam no ritmo da fala
        "deformacoes": [
            {"centro": [600, 370], "raio": 210, "pivo": [630, 610], "movimento": "cabeca_falando"},
            {"centro": [655, 520], "raio": 80, "pivo": [600, 600], "movimento": "pata_falando"},
            {"centro": [850, 460], "raio": 75, "pivo": [960, 420], "movimento": "microfone_falando"},
        ],
    },
}


def gerar_ouvir_falar(ouvindo: Path, falando: Path):
    """Estados "listening" e "speaking" a partir das duas artes (JPEG com
    fundo xadrez FALSO, como a da perseguição). Além do xadrez ligado às
    bordas, tira as ilhas de xadrez presas em vãos fechados (dentro do arco
    do fone, entre o braço do microfone e o notebook) — cinza neutro claro
    e grande demais pra ser brilho do desenho."""
    for estado, origem in (("listening", ouvindo), ("speaking", falando)):
        cfg = OUVIR_FALAR[estado]
        img = np.asarray(Image.open(origem).convert("RGB")).astype(np.float32)
        h, w, _ = img.shape
        lum = img.max(axis=2)
        sat = lum - img.min(axis=2)
        rot_n, n_n = ndimage.label((sat < 16) & (lum > 180))
        tam_n = ndimage.sum(np.ones_like(rot_n), rot_n, range(1, n_n + 1))
        ilhas = np.isin(rot_n, [i + 1 for i in range(n_n) if tam_n[i] > 80])
        frente = _frente_sem_xadrez(img) & ~ilhas

        rot, n = ndimage.label(frente)
        tamanhos = ndimage.sum(frente, rot, range(1, n + 1))
        ordem = [int(i) + 1 for i in np.argsort(-tamanhos) if tamanhos[i] >= 60]
        corpo_id, enfeites = ordem[0], ordem[1:]

        tudo = np.isin(rot, ordem)
        ys, xs = np.where(tudo)
        y0, x0 = max(0, ys.min() - PAD), max(0, xs.min() - PAD)
        y1, x1 = min(h, ys.max() + 1 + PAD), min(w, xs.max() + 1 + PAD)
        c = (slice(y0, y1), slice(x0, x1))

        pasta = DESTINO / estado
        pasta.mkdir(parents=True, exist_ok=True)
        for velho in pasta.glob("*.png"):
            velho.unlink()
        Image.fromarray(np.dstack([img[c], _alpha_xadrez(tudo[c]) * 255]).astype(np.uint8), "RGBA").save(pasta / "0.png")

        # Corpo SEM fill_holes: os vãos tirados acima têm que continuar vazados.
        corpo = Image.fromarray(np.dstack([img[c], _alpha_xadrez((rot == corpo_id)[c]) * 255]).astype(np.uint8), "RGBA")
        corpo.save(pasta / "corpo.png")
        camadas = {
            "largura": int(x1 - x0), "altura": int(y1 - y0), "corpo": "corpo.png",
            "escala": cfg["escala"], "enfeites": [],
            "deformacoes": [
                {**d, "centro": [d["centro"][0] - int(x0), d["centro"][1] - int(y0)],
                 "pivo": [d["pivo"][0] - int(x0), d["pivo"][1] - int(y0)]}
                for d in cfg["deformacoes"]
            ],
        }
        ox0, oy0, ox1, oy1 = cfg["olho"]
        olhos = [(ox0 - int(x0), oy0 - int(y0), ox1 - int(x0), oy1 - int(y0))]
        if olhos:
            _fechar_olhos(corpo, olhos).save(pasta / "corpo_olhos_fechados.png")
            camadas["corpo_olhos_fechados"] = "corpo_olhos_fechados.png"

        for k, e in enumerate(enfeites):
            peca, px, py, _ = _recortar_xadrez(img, rot == e, (x0, y0))
            arquivo = f"deco_{k}.png"
            peca.save(pasta / arquivo)
            camadas["enfeites"].append({
                "arquivo": arquivo, "x": px, "y": py, "tipo": _tipo_enfeite(img, rot == e), "animacao": cfg["enfeites"],
            })
        (pasta / "camadas.json").write_text(json.dumps(camadas, indent=2), encoding="utf-8")
        print(f"{estado:10} cena {x1 - x0}x{y1 - y0}  olhos={'sim' if olhos else 'não'}  "
              f"enfeites: {len(enfeites)}  ilhas de xadrez tiradas: {int(ilhas[c].sum())} px")


def gerar_processando(origem: Path):
    """Capivara "processando vídeo" da tela do vídeo do alarme no celular
    (enquanto o PC grava o clipe) -> assets/alarme/processando.png, uma
    imagem só (sem camadas: é página web, o CSS faz o movimento).

    Mesmo fundo xadrez FALSO; o brilho azul em volta dos dois painéis foi
    misturado com o xadrez no JPEG e sobrava pontilhado — descasca a borda
    clara ali (menos o que é quente: capivara, papeizinhos) sem encostar
    nos "!" azuis. Não tira ilhas claras de dentro: a miniatura do quarto
    tem lençol branco."""
    img = np.asarray(Image.open(origem).convert("RGB")).astype(np.float32)
    r, b = img[..., 0], img[..., 2]
    lum = img.max(axis=2)
    sat = lum - img.min(axis=2)

    def sem_poeira(m):
        rot, n = ndimage.label(m)
        tam = ndimage.sum(m, rot, range(1, n + 1))
        return np.isin(rot, [i + 1 for i in range(n) if tam[i] >= 40])

    f = sem_poeira(_frente_sem_xadrez(img))
    claro = (lum > 150) & (sat < 80)
    zona = np.zeros_like(f)
    for x0, y0, x1, y1 in [(690, 95, 1005, 350), (960, 190, 1480, 555)]:  # os dois painéis
        zona[y0:y1, x0:x1] = True
    zona[85:205, 985:1150] = False  # os "!" azuis
    brilho = zona & (lum > 120) & ~(r > b + 20)
    for _ in range(25):
        borda = f & ~ndimage.binary_erosion(f)
        tirar = borda & (claro | brilho)
        if not tirar.any():
            break
        f &= ~tirar
    f = sem_poeira(f)

    ys, xs = np.where(f)
    c = (slice(ys.min() - 4, ys.max() + 5), slice(xs.min() - 4, xs.max() + 5))
    im = Image.fromarray(np.dstack([img[c], _alpha_xadrez(f[c]) * 255]).astype(np.uint8), "RGBA")
    im.thumbnail((720, 720), Image.LANCZOS)  # 2x do tamanho na tela do celular
    destino = DESTINO.parent / "alarme" / "processando.png"
    destino.parent.mkdir(parents=True, exist_ok=True)
    im.save(destino, optimize=True)
    print(f"processando {im.width}x{im.height} -> {destino}")


if __name__ == "__main__":
    if sys.argv[1] == "--processando":
        gerar_processando(Path(sys.argv[2]))
        sys.exit()
    if sys.argv[1] == "--ouvir-falar":
        gerar_ouvir_falar(Path(sys.argv[2]), Path(sys.argv[3]))
        sys.exit()
    main(Path(sys.argv[1]))
    if len(sys.argv) > 2:
        gerar_perseguicao(Path(sys.argv[2]))
    if len(sys.argv) > 3:
        gerar_carinho(Path(sys.argv[3]))
