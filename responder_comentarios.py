#!/usr/bin/env python3
"""
Responder comentarios de Instagram (viajaconchocolateynata) con Claude.

Usa solo la API oficial de Instagram (graph.instagram.com) y la API de Claude.
No necesita instalar nada: solo Python 3.

Uso:
  python3 responder_comentarios.py comprobar      # prueba la conexión con Instagram y Claude
  python3 responder_comentarios.py borradores     # busca comentarios sin responder y crea borradores.csv
  python3 responder_comentarios.py publicar       # publica las filas de borradores.csv marcadas con "si"
  python3 responder_comentarios.py auto           # redacta y publica directamente, sin revisión
  python3 responder_comentarios.py renovar-token  # solo para tokens IGAA… (los EAA… no caducan)
"""
import csv
import json
import random
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG = BASE / "config.env"
ESTADO = BASE / "estado.json"
BORRADORES = BASE / "borradores.csv"
CONTEXTO = BASE / "contexto.md"

COLUMNAS = ["aprobar", "usuario", "comentario", "respuesta", "publicacion", "fecha", "comment_id"]
SI = {"si", "sí", "s", "x", "yes", "y", "ok"}
NO = {"no", "n"}
MARCA_COMPLETAR = "[COMPLETAR"


# ---------------------------------------------------------------- utilidades

def cargar_config():
    # En la nube (GitHub Actions) no hay config.env: los valores llegan como variables de entorno
    # (las claves, como secretos del repositorio).
    import os
    cfg = {k: v for k, v in os.environ.items() if v and k in {
        "IG_TOKEN", "ANTHROPIC_API_KEY", "MODELO", "PUBLICACIONES", "DIAS_MAX", "MAX_POR_EJECUCION",
        "IG_API_VERSION", "IG_USER_ID", "ESPERA_MIN_MINUTOS", "ESPERA_MAX_MINUTOS",
        "MAX_POR_PASADA_AUTO", "MAX_TOKENS", "RESPALDO_MINUTOS"}}
    if not CONFIG.exists() and not cfg.get("IG_TOKEN"):
        sys.exit("Falta config.env. Copia config.env.ejemplo como config.env y rellénalo.")
    for linea in (CONFIG.read_text(encoding="utf-8").splitlines() if CONFIG.exists() else []):
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        k, v = linea.split("=", 1)
        cfg[k.strip()] = v.strip().strip('"').strip("'")
    for clave in ("IG_TOKEN", "ANTHROPIC_API_KEY"):
        if not cfg.get(clave) or cfg[clave].startswith("pega_aqui"):
            sys.exit(f"Rellena {clave} en config.env")
    return cfg


def guardar_token(nuevo):
    lineas = CONFIG.read_text(encoding="utf-8").splitlines()
    lineas = [f"IG_TOKEN={nuevo}" if l.strip().startswith("IG_TOKEN=") else l for l in lineas]
    CONFIG.write_text("\n".join(lineas) + "\n", encoding="utf-8")


def cargar_estado():
    if ESTADO.exists():
        return json.loads(ESTADO.read_text(encoding="utf-8"))
    return {"respondidos": {}, "ignorados": [], "token_renovado": None}


def guardar_estado(est):
    ESTADO.write_text(json.dumps(est, ensure_ascii=False, indent=2), encoding="utf-8")


def contexto_ssl():
    """Python de python.org en Mac no trae certificados: usamos certifi o los del llavero del sistema."""
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
        return ctx
    except Exception:
        pass
    if sys.platform == "darwin":
        pem = BASE / ".certificados_sistema.pem"
        try:
            if not pem.exists() or pem.stat().st_size < 1000:
                salida = subprocess.run(
                    ["security", "find-certificate", "-a", "-p",
                     "/System/Library/Keychains/SystemRootCertificates.keychain"],
                    capture_output=True, text=True, check=True).stdout
                pem.write_text(salida, encoding="utf-8")
            ctx.load_verify_locations(str(pem))
        except Exception as e:
            print(f"Aviso: no se pudieron cargar los certificados del sistema ({e}).")
    return ctx


SSL_CTX = contexto_ssl()


def http(metodo, url, params=None, form=None, json_body=None, headers=None):
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    datos = None
    headers = dict(headers or {})
    if json_body is not None:
        datos = json.dumps(json_body).encode("utf-8")
        headers["content-type"] = "application/json"
    elif form is not None:
        datos = urllib.parse.urlencode(form).encode("utf-8")
    req = urllib.request.Request(url, data=datos, method=metodo, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=90, context=SSL_CTX) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detalle = e.read().decode("utf-8", errors="replace")
        # Nunca mostramos la query (lleva el token)
        raise RuntimeError(f"HTTP {e.code} en {url.split('?')[0]}: {detalle}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"No se pudo conectar con {url.split('?')[0]}: {e.reason}") from None


def notificar(titulo, texto):
    """Aviso en el Mac (centro de notificaciones, con sonido)."""
    if sys.platform != "darwin":
        return
    def esc(t):
        return t.replace("\\", "\\\\").replace('"', '\\"')[:200]
    try:
        subprocess.run(["osascript", "-e",
                        f'display notification "{esc(texto)}" with title "{esc(titulo)}" sound name "Glass"'],
                       timeout=10, capture_output=True)
    except Exception:
        pass


def leer_borradores():
    if not BORRADORES.exists():
        return []
    with BORRADORES.open(encoding="utf-8-sig", newline="") as f:
        filas = list(csv.DictReader(f, delimiter=";"))
    for fila in filas:  # "id_123…" para que Numbers/Excel no lo convierta en 1,8E+16
        fila["comment_id"] = (fila.get("comment_id") or "").strip().removeprefix("id_")
    return filas


def escribir_borradores(filas):
    with BORRADORES.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNAS, delimiter=";", extrasaction="ignore")
        w.writeheader()
        for fila in filas:
            fila = dict(fila)
            cid = (fila.get("comment_id") or "").strip()
            fila["comment_id"] = f"id_{cid}" if cid.isdigit() else cid
            w.writerow(fila)


def normalizar(texto):
    return " ".join((texto or "").split()).casefold()


# ---------------------------------------------------------------- Instagram

class Instagram:
    def __init__(self, cfg):
        self.token = cfg["IG_TOKEN"]
        # Token de Facebook (EAA…, inicio de sesión unificado): graph.facebook.com y el ID de la cuenta de IG.
        # Token de Instagram (IGAA…): graph.instagram.com y "me".
        self.facebook = self.token.startswith("EAA")
        version = cfg.get("IG_API_VERSION", "v25.0")
        if self.facebook:
            self.base = f"https://graph.facebook.com/{version}"
            self.cuenta = cfg.get("IG_USER_ID") or sys.exit("Falta IG_USER_ID en config.env")
        else:
            self.base = f"https://graph.instagram.com/{version}"
            self.cuenta = "me"

    def get(self, ruta, **params):
        params["access_token"] = self.token
        return http("GET", f"{self.base}/{ruta}", params=params)

    def paginar(self, ruta, maximo, **params):
        res = self.get(ruta, **params)
        datos = []
        while True:
            datos += res.get("data", [])
            siguiente = res.get("paging", {}).get("next")
            if not siguiente or len(datos) >= maximo:
                break
            res = http("GET", siguiente)
        return datos[:maximo]

    def yo(self):
        return self.get(self.cuenta, fields="id,username")

    def publicaciones(self, n):
        return self.paginar(f"{self.cuenta}/media", n, limit=25,
                            fields="id,caption,permalink,timestamp,media_type,comments_count")

    def comentarios(self, media_id):
        return self.paginar(f"{media_id}/comments", 500, limit=50,
                            fields="id,text,username,timestamp,replies{id,text,username,timestamp}")

    def responder(self, comment_id, texto):
        return http("POST", f"{self.base}/{comment_id}/replies",
                    form={"message": texto, "access_token": self.token})

    def renovar(self):
        return http("GET", "https://graph.instagram.com/refresh_access_token",
                    params={"grant_type": "ig_refresh_token", "access_token": self.token})


def renovar_si_toca(cfg, ig, est, forzar=False):
    if ig.facebook:
        if forzar:
            print("Este token (de usuario del sistema) no caduca: no hace falta renovarlo.")
        return
    ultima = est.get("token_renovado")
    if not forzar and ultima and datetime.fromisoformat(ultima) > datetime.now(timezone.utc) - timedelta(days=30):
        return
    try:
        res = ig.renovar()
        guardar_token(res["access_token"])
        ig.token = cfg["IG_TOKEN"] = res["access_token"]
        est["token_renovado"] = datetime.now(timezone.utc).isoformat()
        guardar_estado(est)
        print(f"Token de Instagram renovado (válido {res.get('expires_in', 0) // 86400} días).")
    except RuntimeError as e:
        if forzar:
            raise
        # Un token recién creado (menos de 24 h) aún no se puede renovar: no pasa nada.
        print(f"Aviso: no se pudo renovar el token todavía ({str(e)[:120]}).")


# ---------------------------------------------------------------- Claude

SOSPECHOSO = re.compile(
    r"\b(wait|actually,? the|the comment is|the reply|this reply|must be in|should be in|in english|in spanish|"
    r"as an ai|i should|i'll|let me|note:|idioma|respuesta|el comentario está|debe ser en|en inglés|en español|"
    r"comentario es|traducci|translation)\b", re.I)


def extraer_respuesta(bruto):
    """Saca solo la línea RESPUESTA:. Devuelve None si el formato no es exacto o huele a razonamiento."""
    lineas = [l.strip() for l in bruto.splitlines() if l.strip()]
    resp = [l for l in lineas if l.upper().startswith("RESPUESTA:")]
    idioma = [l for l in lineas if l.upper().startswith("IDIOMA:")]
    if len(resp) != 1 or len(idioma) != 1 or len(lineas) != 2:
        return None  # más líneas de las pedidas = se ha puesto a pensar en voz alta
    texto = resp[0].split(":", 1)[1].strip().strip('"').strip("«»").strip()
    if texto.upper().startswith("OMITIR"):
        return "OMITIR"
    if not texto or "\n" in texto or SOSPECHOSO.search(texto):
        return None
    return texto


def redactar(cfg, contexto, post, com, propio, previas=None, reintento=False, dato=None):
    pie = (post.get("caption") or "(sin texto)")[:2500]
    hilo = [f"@{r.get('username')}: {r.get('text')}"
            for r in com.get("replies", {}).get("data", [])]
    mensaje = (
        f"Publicación ({post.get('media_type')}) de @{propio}: {post.get('permalink')}\n"
        f"<pie_de_foto>\n{pie}\n</pie_de_foto>\n\n"
        f"Comentario de @{com.get('username')}:\n<comentario>\n{com.get('text')}\n</comentario>\n"
        + (f"\nRespuestas ya escritas en ese hilo:\n" + "\n".join(hilo) + "\n" if hilo else "")
        + ("\nRespuestas que ya hemos escrito en esta misma tanda. NO repitas su forma de empezar, "
           "sus expresiones ni su pregunta final; si casi todas llevan pregunta, esta mejor sin ella:\n"
           + "\n".join(f"- {p}" for p in previas[-12:]) + "\n" if previas else "")
        + (f"\nDato que nos da Giancarlo para contestar (úsalo, tradúcelo al idioma del comentario si hace falta "
           f"y no añadas nada que no esté aquí): {dato}\n" if dato else "")
        + "\nContesta EXACTAMENTE con este formato de dos líneas y nada más:\n"
          "IDIOMA: <idioma en que está escrito el comentario>\n"
          "RESPUESTA: <nuestra respuesta, en ese mismo idioma, en una sola línea, sin comillas>\n"
          "Si este comentario no se debe responder, pon RESPUESTA: OMITIR. "
          "Piensa el idioma antes de escribir: nunca corrijas ni comentes la respuesta dentro de ella."
    )
    res = http("POST", "https://api.anthropic.com/v1/messages",
               headers={"x-api-key": cfg["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"},
               json_body={
                   "model": cfg.get("MODELO", "claude-sonnet-5-5"),
                   "max_tokens": int(cfg.get("MAX_TOKENS", 2000)),
                   "system": contexto,
                   "messages": [{"role": "user", "content": mensaje}],
               })
    bruto = "".join(b.get("text", "") for b in res.get("content", []) if b.get("type") == "text").strip()
    texto = extraer_respuesta(bruto)
    solo_emojis = not any(ch.isalnum() for ch in (com.get("text") or ""))
    if solo_emojis and texto and texto.upper() != "OMITIR" and any(ch.isalnum() for ch in texto):
        texto = None  # a un comentario de solo emojis se responde solo con emojis
    completa = (res.get("stop_reason") == "end_turn" and texto is not None
                and (texto.upper().startswith("OMITIR") or len(texto) >= 15 or (solo_emojis and texto)))
    if not completa:
        try:
            with (BASE / "rechazados.log").open("a", encoding="utf-8") as fh:
                fh.write(f"--- {datetime.now():%d/%m %H:%M} @{com.get('username')}: {com.get('text')} "
                         f"[stop={res.get('stop_reason')}]\n{bruto}\n")
        except Exception:
            pass
        texto = texto or ""
        if not reintento:
            return redactar(cfg, contexto, post, com, propio, previas, reintento=True, dato=dato)
        return f"[COMPLETAR: respuesta cortada, escríbela tú] {texto}"
    return texto


# ---------------------------------------------------------------- flujo

def espera_humana(cfg, comment_id):
    """Minutos que esperamos antes de contestar este comentario (fijo por comentario, al azar entre min y max)."""
    rnd = random.Random(comment_id)
    return rnd.uniform(float(cfg.get("ESPERA_MIN_MINUTOS", 1.5)), float(cfg.get("ESPERA_MAX_MINUTOS", 7)))


def pendientes(cfg, ig, est, auto=False):
    """Comentarios de primer nivel, recientes, que aún no tienen respuesta nuestra."""
    propio = ig.yo()["username"]
    ahora = datetime.now(timezone.utc)
    limite = ahora - timedelta(days=int(cfg.get("DIAS_MAX", 30)))
    ya_en_borrador = {f["comment_id"] for f in leer_borradores()}
    descartar = set(est["respondidos"]) | set(est["ignorados"]) | ya_en_borrador
    cache = est.setdefault("posts", {})
    salida = []
    for post in ig.publicaciones(int(cfg.get("PUBLICACIONES", 15))):
        n = post.get("comments_count") or 0
        if not n:
            continue
        previo = cache.get(post["id"])
        if auto and previo and previo["n"] == n and not previo["pend"]:
            continue  # sin comentarios nuevos desde la última vez: no gastamos llamadas
        pend = False
        for c in ig.comentarios(post["id"]):
            if c["id"] in descartar or c.get("username") == propio:
                continue
            fecha = datetime.fromisoformat(c["timestamp"].replace("+0000", "+00:00"))
            if fecha < limite:
                continue
            respuestas = c.get("replies", {}).get("data", [])
            if any(r.get("username") == propio for r in respuestas):
                continue  # ya contestado a mano desde la app
            pend = True
            if auto and ahora - fecha < timedelta(minutes=espera_humana(cfg, c["id"])
                                                      + float(cfg.get("RESPALDO_MINUTOS", 0))):
                continue  # aún es pronto (o este Mac es el de respaldo y le damos ventaja al otro)
            salida.append((post, c))
        cache[post["id"]] = {"n": n, "pend": pend}
    if auto:  # primero los más recientes, para que reciban respuesta a tiempo
        salida.sort(key=lambda pc: pc[1]["timestamp"], reverse=True)
    return propio, salida


def cmd_revisar_risas(cfg):
    """Lista nuestras respuestas con risas (haha, jaja, lol) junto al comentario original."""
    import re
    patron = re.compile(r"\b(ha(ha)+|ja(ja)+|lol)\b", re.I)  # noqa
    ig = Instagram(cfg)
    propio = ig.yo()["username"]
    lineas, n = [], 0
    for post in ig.publicaciones(int(cfg.get("PUBLICACIONES", 15))):
        if not post.get("comments_count"):
            continue
        for c in ig.comentarios(post["id"]):
            for r in c.get("replies", {}).get("data", []):
                if r.get("username") == propio and patron.search(r.get("text", "")):
                    n += 1
                    lineas.append(f"{n}. @{c.get('username')} comentó: {c.get('text')}\n"
                                  f"   Respondimos: {r.get('text')}\n"
                                  f"   Publicación: {post.get('permalink')}\n"
                                  f"   id_respuesta: {r.get('id')}\n")
    texto = "\n".join(lineas) or "No hay respuestas con risas."
    (BASE / "revisar_risas.txt").write_text(texto, encoding="utf-8")
    print(texto)


def cmd_preguntas(cfg):
    """Repasa los comentarios que Claude no supo contestar: tú das el dato, Claude redacta y se publica."""
    filas = leer_borradores()
    pendientes_ = [f for f in filas if MARCA_COMPLETAR in f["respuesta"] or not f["aprobar"].strip()]
    if not pendientes_:
        print("No hay preguntas pendientes. 👌")
        return
    est = cargar_estado()
    ig = Instagram(cfg)
    propio = ig.yo()["username"]
    contexto = CONTEXTO.read_text(encoding="utf-8")
    indice = None
    quedan = [f for f in filas if f not in pendientes_]
    for f in pendientes_:
        if not f["comment_id"].isdigit():
            indice = indice or indice_comentarios(cfg, ig)
            encontrado = indice.get((f["usuario"], normalizar(f["comentario"])))
            if not encontrado:
                quedan.append(f)
                continue
            f["comment_id"] = encontrado[0]
        print("\n" + "─" * 60)
        print(f"@{f['usuario']} pregunta:\n  {f['comentario']}")
        print(f"Publicación: {f['publicacion']}")
        print(f"Borrador de Claude:\n  {f['respuesta']}")
        dato = input("\nEscribe el dato que falta (o =texto para poner tu respuesta tal cual, "
                     "Intro para dejarlo para luego, «no» para no responder):\n> ").strip()
        if not dato:
            quedan.append(f)
            continue
        if dato.lower() == "no":
            est["ignorados"].append(f["comment_id"])
            continue
        if dato.startswith("="):
            texto = dato[1:].strip()
        else:
            post = {"caption": "", "media_type": "", "permalink": f["publicacion"]}
            com = {"username": f["usuario"], "text": f["comentario"]}
            texto = redactar(cfg, contexto, post, com, propio, dato=dato)
            if MARCA_COMPLETAR in texto or texto == "OMITIR":
                print("Claude no ha sabido redactarla. Escríbela tú con =texto la próxima vez.")
                quedan.append(f)
                continue
            # lo apuntamos para que la próxima vez lo sepa solo
            with CONTEXTO.open("a", encoding="utf-8") as fh:
                fh.write(f"\n- Dato confirmado por nosotros (pregunta «{f['comentario'][:80]}»): {dato}")
        print(f"\nRespuesta: {texto}")
        if input("¿Publicar? (s/n) > ").strip().lower() not in SI:
            quedan.append(f)
            continue
        try:
            ig.responder(f["comment_id"], texto)
            est["respondidos"][f["comment_id"]] = texto
            print("  ✓ Publicada")
        except RuntimeError as e:
            print(f"  ✗ {e}")
            quedan.append(f)
        guardar_estado(est)
    guardar_estado(est)
    escribir_borradores(quedan)
    print("\nListo.")


def cmd_comprobar(cfg):
    ig = Instagram(cfg)
    yo = ig.yo()
    print(f"Instagram OK: conectado como @{yo['username']}")
    pubs = ig.publicaciones(3)
    print(f"Últimas publicaciones leídas: {len(pubs)}")
    contexto = CONTEXTO.read_text(encoding="utf-8")
    prueba = redactar(cfg, contexto, {"caption": "Atardecer en Arequipa", "media_type": "IMAGE",
                                      "permalink": "(prueba)"},
                      {"username": "prueba", "text": "¡Qué pasada de foto! 😍"}, yo["username"])
    print(f"Claude OK. Respuesta de prueba: {prueba}")


def cmd_borradores(cfg, auto=False):
    est = cargar_estado()
    ig = Instagram(cfg)
    renovar_si_toca(cfg, ig, est)
    contexto = CONTEXTO.read_text(encoding="utf-8")
    propio, lista = pendientes(cfg, ig, est, auto)
    guardar_estado(est)
    maximo = int(cfg.get("MAX_POR_PASADA_AUTO" if auto else "MAX_POR_EJECUCION", 3 if auto else 30))
    if auto and not lista:
        return  # nada que hacer en esta pasada (no llenamos el registro)
    if auto:
        print(f"\n=== {datetime.now().strftime('%d/%m/%Y %H:%M')} · listos para responder: {len(lista)} ===", flush=True)
    else:
        print(f"Comentarios sin responder: {len(lista)} (se procesan como máximo {maximo})")

    filas = []  # solo las nuevas de esta pasada
    previas = [f["respuesta"] for f in leer_borradores()]
    publicados = omitidos = 0
    for post, c in lista[:maximo]:
        texto = redactar(cfg, contexto, post, c, propio, previas)
        if texto.upper().startswith("OMITIR") or not texto:
            est["ignorados"].append(c["id"])
            omitidos += 1
            continue
        previas.append(texto)
        if auto and MARCA_COMPLETAR not in texto and "\n" not in texto:
            try:  # el otro Mac puede haber contestado mientras redactábamos
                ya = ig.get(f'{c["id"]}/replies', fields="username").get("data", [])
            except RuntimeError:
                ya = []
            if any(r.get("username") == propio for r in ya):
                est["respondidos"][c["id"]] = "(respondido desde el otro Mac)"
                guardar_estado(est)
                continue
            ig.responder(c["id"], texto)
            est["respondidos"][c["id"]] = texto
            publicados += 1
            guardar_estado(est)
            print(f"  ✓ {datetime.now().strftime('%H:%M')} @{c['username']}: {texto}", flush=True)
            time.sleep(random.uniform(20, 75))  # un respiro entre respuestas de la misma pasada
            continue
        if auto:
            notificar("Pregunta en Instagram 📩", f"@{c.get('username')}: {c.get('text', '')}")
        filas.append({
            "aprobar": "",
            "usuario": c.get("username", ""),
            "comentario": c.get("text", "").replace("\n", " "),
            "respuesta": texto,
            "publicacion": post.get("permalink", ""),
            "fecha": c.get("timestamp", "")[:10],
            "comment_id": c["id"],
        })
    guardar_estado(est)
    if filas:
        escribir_borradores(leer_borradores() + filas)
    nuevos = len(lista[:maximo]) - omitidos - publicados
    if auto:
        if not (publicados or omitidos or nuevos):
            return
        print(f"Publicadas: {publicados} · Omitidas (spam/bots): {omitidos} · "
              f"Pendientes de revisar (les falta un dato): {nuevos}")
    else:
        print(f"Borradores nuevos: {nuevos} · Omitidos (spam/bots): {omitidos}")
    if nuevos:
        print(f"Revisa {BORRADORES.name}: pon «si» en la columna aprobar (o «no» para descartar), "
              f"edita la respuesta si quieres y ejecuta: python3 {Path(__file__).name} publicar")


def indice_comentarios(cfg, ig):
    """(usuario, texto) -> (id, ya_respondido) de los comentarios recientes, para recuperar IDs estropeados."""
    propio = ig.yo()["username"]
    indice = {}
    for post in ig.publicaciones(int(cfg.get("PUBLICACIONES", 15))):
        if not post.get("comments_count"):
            continue
        for c in ig.comentarios(post["id"]):
            hecho = any(r.get("username") == propio for r in c.get("replies", {}).get("data", []))
            indice[(c.get("username"), normalizar(c.get("text")))] = (c["id"], hecho)
    return indice


def cmd_publicar(cfg):
    est = cargar_estado()
    ig = Instagram(cfg)
    quedan, hechos = [], 0
    filas = leer_borradores()
    indice = None
    if any(not f["comment_id"].isdigit() for f in filas):
        print("Recuperando identificadores de comentarios (el CSV se guardó con otro programa)…")
        indice = indice_comentarios(cfg, ig)
    for f in filas:
        if not f["comment_id"].isdigit():
            encontrado = indice.get((f["usuario"], normalizar(f["comentario"])))
            if not encontrado:
                print(f"  ! @{f['usuario']}: no encuentro ese comentario (¿borrado?), lo dejo pendiente.")
                quedan.append(f)
                continue
            f["comment_id"], ya = encontrado
            if ya:
                est["respondidos"].setdefault(f["comment_id"], "(ya respondido)")
                print(f"  · @{f['usuario']}: ya tenía respuesta nuestra, lo salto.")
                continue
        marca = (f.get("aprobar") or "").strip().lower()
        if marca in SI:
            texto = f["respuesta"].strip()
            if MARCA_COMPLETAR in texto or not texto:
                print(f"  ! @{f['usuario']}: la respuesta tiene un [COMPLETAR…] sin rellenar, no se publica.")
                quedan.append(f)
                continue
            if f["comment_id"] in est["respondidos"]:
                continue
            try:
                ig.responder(f["comment_id"], texto)
            except RuntimeError as e:
                print(f"  ✗ @{f['usuario']}: {e}")
                quedan.append(f)
                continue
            est["respondidos"][f["comment_id"]] = texto
            guardar_estado(est)
            hechos += 1
            print(f"  ✓ @{f['usuario']}: {texto}")
            time.sleep(3)
        elif marca in NO:
            est["ignorados"].append(f["comment_id"])
        else:
            quedan.append(f)
    guardar_estado(est)
    escribir_borradores(quedan)
    print(f"Publicadas: {hechos} · Siguen pendientes en {BORRADORES.name}: {len(quedan)}")


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in {"comprobar", "borradores", "publicar", "auto", "renovar-token", "revisar-risas", "preguntas"}:
        sys.exit(__doc__)
    cfg = cargar_config()
    orden = sys.argv[1]
    if orden == "comprobar":
        cmd_comprobar(cfg)
    elif orden == "borradores":
        cmd_borradores(cfg)
    elif orden == "auto":
        try:
            cmd_borradores(cfg, auto=True)
        except Exception as e:
            print(f"Error: {e}")
    elif orden == "publicar":
        cmd_publicar(cfg)
    elif orden == "preguntas":
        cmd_preguntas(cfg)
    elif orden == "revisar-risas":
        cmd_revisar_risas(cfg)
    elif orden == "renovar-token":
        renovar_si_toca(cfg, Instagram(cfg), cargar_estado(), forzar=True)


if __name__ == "__main__":
    main()
