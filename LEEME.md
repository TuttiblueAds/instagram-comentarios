# Respuestas automáticas a comentarios de @viajaconchocolateynata

GitHub Actions ejecuta `responder_comentarios.py auto` cada 5 minutos (archivo `.github/workflows/comentarios.yml`).
Claude redacta la respuesta según `contexto.md` y la publica con la API oficial de Instagram.
Antes de publicar comprueba si ya hay respuesta vuestra, así que puede convivir con los Macs.

Claves (nunca en el repositorio): Settings › Secrets and variables › Actions › secretos `IG_TOKEN` y `ANTHROPIC_API_KEY`.

- Lanzarlo a mano: pestaña Actions › «Responder comentarios de Instagram» › Run workflow.
- Pausarlo: Actions › el flujo › «…» › Disable workflow.
- Cambiar el tono: editar `contexto.md`.
