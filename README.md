# ZYN Giveaway Hub
Sorteos con admin panel funcional + bot de Telegram. Sin dependencias (Python estándar).
Variables Railway: ADMIN_EMAILS (tu Gmail), ADMIN_PASSWORD (tu contraseña de admin), SECRET_KEY, PORT automático. Volumen /data para la DB.
Admin web: /admin con Gmail + contraseña. Crear/editar/cerrar sorteos, ver participantes, elegir ganador, exportar CSV.

## Bot de Telegram (giveaways)
Variables extra: BOT_TOKEN (token del bot nuevo creado en BotFather), ADMIN_IDS (tu ID de Telegram, ej. 6507117935), WEBAPP_URL (URL pública de esta web, ej. https://zyn-giveaway-production.up.railway.app).
- /start: mensaje de bienvenida personalizado cada vez, con su nombre, @usuario y su ID.
- Todos los botones verdes.
- 🎁 Open Giveaway: abre la web de sorteos (Mini App).
- 🏆 Ver sorteos / 👤 Mi perfil.
- 🛠️ Open Admin Panel: solo aparece para ADMIN_IDS (para ti), abre /admin de la web. Comando /admin igual, solo admin.
