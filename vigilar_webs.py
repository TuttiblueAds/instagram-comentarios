"""Vigila las webs de Tuttiblue y avisa si alguna se cae.

Lo ejecuta GitHub Actions (.github/workflows/vigilar-webs.yml) cada 30 minutos.
- Si una web no responde (tras 3 intentos) o su certificado SSL caduca en menos de 14 días,
  abre una «issue» en este repositorio: GitHub os manda un correo y un aviso en la app.
- Cuando vuelve a funcionar, lo comenta en esa issue y la cierra sola.

Para añadir o quitar webs, edita la lista WEBS.
"""

import json
import os
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

WEBS = [
    "https://tuttiblueads.com/",
    "https://viajaconchocolateynata.com/",
    "https://azuloweddings.com/",
    "https://tuttibluefilms.com/",
]

INTENTOS = 3
ESPERA_ENTRE_INTENTOS = 20  # segundos
DIAS_AVISO_SSL = 14
NAVEGADOR = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def comprobar_web(url):
    """Devuelve None si va bien o un texto con el problema."""
    ultimo = ""
    for intento in range(INTENTOS):
        if intento:
            time.sleep(ESPERA_ENTRE_INTENTOS)
        inicio = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": NAVEGADOR})
            with urllib.request.urlopen(req, timeout=30) as r:
                r.read(2048)
                segundos = time.time() - inicio
                print(f"  OK {url} → {r.status} en {segundos:.1f} s")
                return None
        except urllib.error.HTTPError as e:
            ultimo = f"responde con error {e.code} ({e.reason})"
        except Exception as e:  # sin conexión, tiempo agotado, DNS, SSL…
            ultimo = f"no responde ({type(e).__name__}: {str(e)[:150]})"
        print(f"  Intento {intento + 1}/{INTENTOS} {url}: {ultimo}")
    return ultimo


def dias_certificado(url):
    host = url.split("/")[2]
    ctx = ssl.create_default_context()
    with socket.create_connection((host, 443), timeout=20) as s:
        with ctx.wrap_socket(s, server_hostname=host) as ss:
            caduca = ssl.cert_time_to_seconds(ss.getpeercert()["notAfter"])
    return int((caduca - time.time()) // 86400)


# ---------------------------------------------------------------- GitHub

API = "https://api.github.com"
REPO = os.environ.get("GITHUB_REPOSITORY", "")
TOKEN = os.environ.get("GITHUB_TOKEN", "")


def gh(metodo, ruta, datos=None):
    req = urllib.request.Request(
        f"{API}{ruta}", method=metodo,
        data=json.dumps(datos).encode() if datos is not None else None,
        headers={"Authorization": f"Bearer {TOKEN}",
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"null")


def issues_abiertas():
    lista = gh("GET", f"/repos/{REPO}/issues?state=open&per_page=100")
    return {i["title"]: i for i in lista if "pull_request" not in i}


def titulo(url):
    return f"⚠️ Problema en {url.split('/')[2]}"


def main():
    ahora = datetime.now(timezone.utc).astimezone().strftime("%d-%m-%Y %H:%M UTC")
    problemas = {}
    for url in WEBS:
        print(f"Comprobando {url}")
        fallo = comprobar_web(url)
        if not fallo:
            try:
                dias = dias_certificado(url)
                print(f"  Certificado SSL: caduca en {dias} días")
                if dias < DIAS_AVISO_SSL:
                    fallo = (f"el certificado SSL caduca en {dias} días: "
                             "revisad la renovación en Piensa Solutions")
            except Exception as e:
                print(f"  No se pudo leer el certificado: {e}")
        if fallo:
            problemas[url] = fallo

    if not TOKEN:
        print("\n(Sin GITHUB_TOKEN: solo comprobación, sin avisos.)")
        sys.exit(1 if problemas else 0)

    abiertas = issues_abiertas()
    for url in WEBS:
        t = titulo(url)
        if url in problemas and t not in abiertas:
            gh("POST", f"/repos/{REPO}/issues", {
                "title": t,
                "body": (f"**{url}** {problemas[url]}.\n\n"
                         f"Detectado el {ahora} tras {INTENTOS} intentos.\n\n"
                         "Cuando vuelva a funcionar, esta issue se cerrará sola."),
            })
            print(f"Aviso abierto: {t}")
        elif url not in problemas and t in abiertas:
            n = abiertas[t]["number"]
            gh("POST", f"/repos/{REPO}/issues/{n}/comments",
               {"body": f"✅ {url} vuelve a funcionar ({ahora})."})
            gh("PATCH", f"/repos/{REPO}/issues/{n}", {"state": "closed"})
            print(f"Aviso cerrado: {t}")

    print("\nResumen:", "todo bien" if not problemas else f"{len(problemas)} web(s) con problemas")


if __name__ == "__main__":
    main()
