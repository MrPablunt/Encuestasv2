"""Contexto del navegador de ySense."""


async def abrir_principal(entorno, pw, cfg: dict, fp: dict):
    entorno.PROFILE.mkdir(parents=True, exist_ok=True)
    kw = {}
    if cfg["proxy"].get("activo") and cfg["proxy"].get("server"):
        kw["proxy"] = {"server": cfg["proxy"]["server"]}
        if cfg["proxy"].get("username"):
            kw["proxy"]["username"] = cfg["proxy"]["username"]
            kw["proxy"]["password"] = entorno.dec(cfg["proxy"].get("password_enc", ""))
        entorno.log.info("proxy activo: %s", cfg["proxy"]["server"])
    base = dict(
        user_data_dir=str(entorno.PROFILE),
        headless=cfg["behavior"]["headless"],
        args=entorno.browser_args(fp),
        ignore_default_args=["--enable-automation"],
        viewport={"width": fp["viewport_w"], "height": fp["viewport_h"]},
        screen={"width": fp["screen_w"], "height": fp["screen_h"]},
        device_scale_factor=fp["dpr"],
        locale="es-MX",
        timezone_id="America/Mexico_City",
        user_agent=entorno.ua_desde_fp(fp),
        geolocation={"latitude": fp["lat"], "longitude": fp["lon"]},
        permissions=["geolocation", "notifications"],
        accept_downloads=True,
        extra_http_headers=entorno.headers_fp(fp),
        **kw,
    )
    canal = cfg["stealth"].get("channel", "")
    if canal:
        try:
            ctx = await pw.chromium.launch_persistent_context(channel=canal, **base)
            await entorno.apply_stealth(ctx, fp, cfg)
            return ctx
        except Exception as e:
            entorno.log.warning("canal %s no disponible (%s); uso Chromium empaquetado.",
                        canal, e)
    ctx = await pw.chromium.launch_persistent_context(**base)
    await entorno.apply_stealth(ctx, fp, cfg)
    return ctx
