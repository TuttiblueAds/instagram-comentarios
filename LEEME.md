# Respuestas automáticas a comentarios de @viajaconchocolateynata

GitHub Actions ejecuta `responder_comentarios.py auto` cada 5 minutos (archivo `.github/workflows/comentarios.yml`).
Claude redacta la respuesta según `contexto.md` y la publica con la API oficial de Instagram.
Antes de publicar comprueba si ya hay respuesta vuestra, así que puede convivir con los Macs.

Claves (nunca en el repositorio): Settings › Secrets and variables › Actions › secretos `IG_TOKEN` y `ANTHROPIC_API_KEY`.

- Lanzarlo a mano: pestaña Actions › «Responder comentarios de Instagram» › Run workflow.
- Pausarlo: Actions › el flujo › «…» › Disable workflow.
- Cambiar el tono: editar `contexto.md`.

## Otras tareas automáticas de este repositorio

- **Vigilar webs** (`vigilar_webs.py`, `.github/workflows/vigilar-webs.yml`): cada 30 minutos comprueba tuttiblueads.com, viajaconchocolateynata.com, azuloweddings.com y tuttibluefilms.com. Si una no responde o su certificado SSL caduca en menos de 14 días, abre una *issue* (os llega un correo de GitHub); cuando vuelve, la cierra sola. Para añadir o quitar webs, editad la lista `WEBS`.
- **Latido** (`.github/workflows/latido.yml`): los días 1 y 15 de cada mes guarda la fecha en `latido.txt`. Sirve para que GitHub no desactive las tareas programadas por llevar 60 días sin cambios.
