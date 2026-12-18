# Hermes Agent · versión de geeknik

Hermes Agent es un asistente para la terminal y los servicios de mensajería. Esta versión permite revisar lo que aprende el agente, mantener sus habilidades y medir los resultados de las sesiones de programación.

## Instalación rápida

Sigue la [guía de instalación de esta versión](README.md#install-this-fork). El instalador necesita tanto `HERMES_REPO_URL=https://github.com/geeknik/hermes-agent.git` como el canal `main`. Si omites la URL, puede instalar el proyecto original.

## Primeros pasos

1. Ejecuta `hermes doctor` para comprobar la instalación.
2. Elige un proveedor y un modelo con `hermes model`. Esta versión excluye el complemento de Google que ofrece Connect with Gemini y el acceso directo mediante una clave de Gemini.
3. Ejecuta `hermes` para iniciar una conversación. Dentro de la sesión, escribe `/attention` para ver las decisiones pendientes.

## Mantenimiento

- Con `/memory pending` puedes revisar los cambios de memoria propuestos antes de aprobarlos.
- Desde la terminal, consulta `hermes curator status`. Para ver qué habilidades locales podrías incorporar al mantenimiento automático, usa `hermes curator adopt --all-unmanaged --dry-run`.
- Si activaste el [registro de programación](plugins/experience_ledger/README.md), consulta `hermes improve weekly` para comparar las dos últimas semanas. Los recordatorios por sí solos no inician pruebas de pago.
- Al ejecutar `hermes update`, comprueba que aparezcan `geeknik/hermes-agent` y el canal `main`.

## Documentación

[Comandos de la terminal](apps/docs/content/en/reference/cli-commands.md) · [Comandos del chat](apps/docs/content/en/reference/slash-commands.md) · [Informar de un problema](https://github.com/geeknik/hermes-agent/issues)

## Licencia

Esta versión deriva de [Hermes Agent de Nous Research](https://github.com/NousResearch/hermes-agent). Consulta la [licencia MIT y el aviso sobre credenciales de terceros](LICENSE).
