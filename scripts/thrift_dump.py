"""Decodificador genérico de Thrift binário (sem schema), só para inspeção."""
import struct, sys, datetime
def ler(b, i, t, prof):
    pad = "  " * prof
    if t == 2:  return b[i] != 0, i + 1
    if t == 3:  return struct.unpack(">b", b[i:i+1])[0], i + 1
    if t == 4:  return struct.unpack(">d", b[i:i+8])[0], i + 8
    if t == 6:  return struct.unpack(">h", b[i:i+2])[0], i + 2
    if t == 8:  return struct.unpack(">i", b[i:i+4])[0], i + 4
    if t == 10:
        v = struct.unpack(">q", b[i:i+8])[0]
        if 1.6e12 < v < 2.0e12: v = f"{v} ({datetime.datetime.fromtimestamp(v/1000):%d/%m %H:%M:%S})"
        return v, i + 8
    if t == 11:
        n = struct.unpack(">i", b[i:i+4])[0]; s = b[i+4:i+4+n]
        try: s = s.decode("utf-8")
        except: s = s.hex()
        return repr(s), i + 4 + n
    if t == 12: return estrutura(b, i, prof + 1)
    if t in (14, 15):
        et, n = b[i], struct.unpack(">i", b[i+1:i+5])[0]; i += 5; itens = []
        for _ in range(n):
            v, i = ler(b, i, et, prof + 1); itens.append(v)
        return itens, i
    if t == 13:
        kt, vt, n = b[i], b[i+1], struct.unpack(">i", b[i+2:i+6])[0]; i += 6; d = []
        for _ in range(n):
            k, i = ler(b, i, kt, prof + 1); v, i = ler(b, i, vt, prof + 1); d.append((k, v))
        return d, i
    raise ValueError(f"tipo {t} em {i}")
def estrutura(b, i, prof=0):
    campos = {}
    while True:
        t = b[i]; i += 1
        if t == 0: return campos, i
        fid = struct.unpack(">h", b[i:i+2])[0]; i += 2
        campos[fid], i = ler(b, i, t, prof)
import pprint, gzip
b = open(sys.argv[1], "rb").read()
if b[:2] == b"\x1f\x8b": b = gzip.decompress(b)
pprint.pprint(estrutura(b, 0)[0], width=140)
