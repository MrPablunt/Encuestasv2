"""Cliente del proveedor opcional de captcha."""

import asyncio


class TwoCaptcha:
    def __init__(self, k: str):
        self.k = k
        self.api = "https://2captcha.com"

    async def solve(self, kind: str, sitekey: str, url: str):
        import httpx
        if not sitekey:
            self.entorno.log.warning("2captcha: sin sitekey.")
            return None
        method = {"recaptcha": "userrecaptcha", "hcaptcha": "hcaptcha",
                  "turnstile": "turnstile"}.get(kind)
        if not method:
            return None
        campo = "googlekey" if kind == "recaptcha" else "sitekey"
        try:
            async with httpx.AsyncClient(timeout=40) as c:
                r = await c.post(self.api + "/in.php", data={
                    "key": self.k, "method": method, campo: sitekey,
                    "pageurl": url, "json": 1})
                d = r.json()
                if d.get("status") != 1:
                    self.entorno.log.warning("2captcha: %s", d.get("request"))
                    return None
                tid = d["request"]
                for _ in range(40):
                    await asyncio.sleep(5)
                    r = await c.get(self.api + "/res.php", params={
                        "key": self.k, "action": "get", "id": tid, "json": 1})
                    d = r.json()
                    if d.get("status") == 1:
                        return d["request"]
                    if d.get("request") != "CAPCHA_NOT_READY":
                        self.entorno.log.warning("2captcha: %s", d.get("request"))
                        return None
        except Exception as e:
            self.entorno.log.warning("2captcha excepción: %s", e)
        return None
