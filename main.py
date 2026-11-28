import os
import re
import json
import asyncio
import traceback
import requests
from playwright.async_api import async_playwright

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# Parâmetros da busca
ORIGIN = "RIO"          # Todos os aeroportos do Rio (GIG/SDU)
DEST = "VCP"            # Viracopos (Campinas)
DATE_OUT_ISO = "2027-09-28"
DATE_IN_ISO = "2027-09-30"
DATE_OUT_BR = "28/09/2027"
DATE_IN_BR = "30/09/2027"

MAX_OUT_HOUR = 10       # Ida até 10:59
MIN_IN_HOUR = 19        # Volta a partir de 19:00


def send_telegram_message(message: str):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("\n⚠️ TELEGRAM_BOT_TOKEN ou TELEGRAM_CHAT_ID não configurados!")
        print(message)
        return

    token = TELEGRAM_BOT_TOKEN.strip()
    if not token.startswith("bot"):
        token = f"bot{token}"

    url = f"https://api.telegram.org/{token}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID.strip(),
        "text": message,
        "disable_web_page_preview": True
    }
    try:
        res = requests.post(url, json=payload, timeout=15)
        if res.status_code == 200 and res.json().get("ok"):
            print("✅ Relatório enviado ao Telegram!")
        else:
            print(f"❌ Erro Telegram: {res.text}")
    except Exception as e:
        print(f"❌ Falha ao enviar Telegram: {e}")


def parse_hour(time_str: str) -> int:
    match = re.search(r'(\d{1,2}):(\d{2})', str(time_str))
    if not match:
        return -1
    hour = int(match.group(1))
    upper = str(time_str).upper()
    if 'PM' in upper and hour < 12:
        hour += 12
    elif 'AM' in upper and hour == 12:
        hour = 0
    return hour


def extract_price_float(price_str: str) -> float:
    clean = re.sub(r'[^\d,]', '', price_str).replace(',', '.')
    try:
        return float(clean)
    except ValueError:
        digits = re.sub(r'[^\d]', '', price_str)
        return float(digits) if digits else float('inf')


async def human_type(locator, text: str):
    await locator.click()
    await locator.fill("")
    for char in text:
        await locator.type(char, delay=120)
    await asyncio.sleep(1.2)


# ------------------------------------------------------------------
# 1. AZUL LINHAS AÉREAS (Preenchimento Real + Interceptação API)
# ------------------------------------------------------------------
async def scrape_azul(context):
    print("🔎 [1/2] Abrindo site da Azul e preenchendo formulário...")
    page = await context.new_page()
    api_payloads = []
    flights = []

    async def handle_response(response):
        url = response.url.lower()
        if any(k in url for k in ["availability", "flight", "trips", "offers"]) and response.status == 200:
            try:
                ct = response.headers.get("content-type", "")
                if "json" in ct:
                    data = await response.json()
                    api_payloads.append(data)
            except Exception:
                pass

    page.on("response", handle_response)

    try:
        await page.goto("https://www.voeazul.com.br/br/pt/home", wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(4000)

        # Fecha banner de cookies se existir
        for selector in ['#onetrust-accept-btn-handler', 'button:has-text("Aceitar")', 'button:has-text("Prosseguir")']:
            try:
                btn = page.locator(selector).first
                if await btn.is_visible(timeout=2000):
                    await btn.click()
                    await page.wait_for_timeout(1000)
            except Exception:
                pass

        # Preenche Origem (RIO)
        origin_input = page.locator(
            'input[placeholder*="Origem" i], input[aria-label*="Origem" i], input[id*="origin" i], input[name*="origin" i]'
        ).first
        await human_type(origin_input, ORIGIN)
        await page.keyboard.press("ArrowDown")
        await page.keyboard.press("Enter")
        await page.wait_for_timeout(1000)

        # Preenche Destino (VCP)
        dest_input = page.locator(
            'input[placeholder*="Destino" i], input[aria-label*="Destino" i], input[id*="destination" i], input[name*="destination" i]'
        ).first
        await human_type(dest_input, DEST)
        await page.keyboard.press("ArrowDown")
        await page.keyboard.press("Enter")
        await page.wait_for_timeout(1000)

        # Preenche Datas de Ida e Volta
        date_out_input = page.locator(
            'input[placeholder*="Ida" i], input[aria-label*="Ida" i], input[id*="departure" i]'
        ).first
        if await date_out_input.is_visible(timeout=3000):
            await human_type(date_out_input, DATE_OUT_BR)
            await page.keyboard.press("Tab")

        date_in_input = page.locator(
            'input[placeholder*="Volta" i], input[aria-label*="Volta" i], input[id*="return" i]'
        ).first
        if await date_in_input.is_visible(timeout=3000):
            await human_type(date_in_input, DATE_IN_BR)
            await page.keyboard.press("Escape")

        # Clica no botão Buscar Voos
        search_btn = page.locator(
            'button:has-text("Buscar voos"), button:has-text("Buscar"), button[type="submit"]'
        ).first
        await search_btn.click()

        # Aguarda carregamento dos resultados
        await page.wait_for_timeout(12000)

        # 1ª Tentativa: Extração via JSON interceptado da API da Azul
        for payload in api_payloads:
            raw_str = json.dumps(payload)
            if "VCP" in raw_str and ("price" in raw_str.lower() or "fare" in raw_str.lower()):
                # Varre objetos de voo dentro do JSON retornado
                matches = re.findall(
                    r'"departureDate"\s*:\s*"[^"]*T(\d{2}:\d{2})[^"]*".*?"arrivalDate"\s*:\s*"[^"]*T(\d{2}:\d{2})[^"]*".*?"(?:amount|totalPrice|price)"\s*:\s*(\d+(?:\.\d+)?)',
                    raw_str
                )
                for dep, arr, val in matches:
                    dep_h = parse_hour(dep)
                    if 0 <= dep_h <= MAX_OUT_HOUR:
                        price_fmt = f"R$ {float(val):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                        flights.append({
                            "airline": "Azul (API)",
                            "leg": "Ida",
                            "departure": dep,
                            "arrival": arr,
                            "price": price_fmt,
                            "price_num": float(val)
                        })

        # 2ª Tentativa (Fallback): Leitura dos cards renderizados na tela
        if not flights:
            body_text = await page.inner_text("body")
            blocks = re.split(r'\n{2,}', body_text)
            seen = set()
            for block in blocks:
                if "R$" in block and ":" in block:
                    times = re.findall(r'\b\d{2}:\d{2}\b', block)
                    prices = re.findall(r'R\$\s*[\d\.]+(?:,\d{2})?', block)
                    if len(times) >= 2 and prices:
                        dep_h = parse_hour(times[0])
                        if 0 <= dep_h <= MAX_OUT_HOUR:
                            best_price = min(prices, key=extract_price_float)
                            key = (times[0], times[1], best_price)
                            if key not in seen:
                                seen.add(key)
                                flights.append({
                                    "airline": "Azul",
                                    "leg": "Ida",
                                    "departure": times[0],
                                    "arrival": times[1],
                                    "price": best_price.replace("\xa0", " "),
                                    "price_num": extract_price_float(best_price)
                                })

        if not flights:
            await page.screenshot(path="debug_azul.png", full_page=True)
            print("📸 Screenshot salva em debug_azul.png")

    except Exception as e:
        print(f"⚠️ Erro Azul: {e}")
        await page.screenshot(path="debug_azul_error.png")
    finally:
        await page.close()

    return flights


# ------------------------------------------------------------------
# 2. GOL LINHAS AÉREAS (Preenchimento Real + Interceptação API)
# ------------------------------------------------------------------
async def scrape_gol(context):
    print("🔎 [2/2] Abrindo site da GOL e preenchendo formulário...")
    page = await context.new_page()
    api_payloads = []
    flights = []

    async def handle_response(response):
        url = response.url.lower()
        if any(k in url for k in ["air-bounds", "search", "offers", "flight", "availability"]) and response.status == 200:
            try:
                ct = response.headers.get("content-type", "")
                if "json" in ct:
                    data = await response.json()
                    api_payloads.append(data)
            except Exception:
                pass

    page.on("response", handle_response)

    try:
        await page.goto("https://www.voegol.com.br/", wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(4500)

        # Fecha banner de cookies LGPD da GOL
        for selector in ['#onetrust-accept-btn-handler', 'button:has-text("Aceitar todos os cookies")', 'button:has-text("Concordar")']:
            try:
                btn = page.locator(selector).first
                if await btn.is_visible(timeout=2000):
                    await btn.click()
                    await page.wait_for_timeout(1000)
            except Exception:
                pass

        # Preenche Origem (RIO)
        origin_input = page.locator(
            'input[placeholder*="Saindo de" i], input[aria-label*="Origem" i], input[id*="origin" i], input[name*="origin" i]'
        ).first
        await human_type(origin_input, ORIGIN)
        await page.keyboard.press("ArrowDown")
        await page.keyboard.press("Enter")
        await page.wait_for_timeout(1000)

        # Preenche Destino (VCP)
        dest_input = page.locator(
            'input[placeholder*="Indo para" i], input[aria-label*="Destino" i], input[id*="destination" i], input[name*="destination" i]'
        ).first
        await human_type(dest_input, DEST)
        await page.keyboard.press("ArrowDown")
        await page.keyboard.press("Enter")
        await page.wait_for_timeout(1000)

        # Preenche Datas
        date_out_input = page.locator(
            'input[placeholder*="Ida" i], input[aria-label*="Ida" i], input[id*="departure" i]'
        ).first
        if await date_out_input.is_visible(timeout=3000):
            await human_type(date_out_input, DATE_OUT_BR)
            await page.keyboard.press("Tab")

        date_in_input = page.locator(
            'input[placeholder*="Volta" i], input[aria-label*="Volta" i], input[id*="return" i]'
        ).first
        if await date_in_input.is_visible(timeout=3000):
            await human_type(date_in_input, DATE_IN_BR)
            await page.keyboard.press("Escape")

        # Clica em Buscar Voos
        search_btn = page.locator(
            'button:has-text("Buscar voos"), button:has-text("Comprar"), button[type="submit"]'
        ).first
        await search_btn.click()

        # Aguarda carregamento da vitrine da GOL (b2c.voegol.com.br)
        await page.wait_for_timeout(14000)

        # 1ª Tentativa: Extração via JSON da API da GOL
        for payload in api_payloads:
            raw_str = json.dumps(payload)
            if "VCP" in raw_str and ("total" in raw_str.lower() or "amount" in raw_str.lower()):
                matches = re.findall(
                    r'"departureDateTime"\s*:\s*"[^"]*T(\d{2}:\d{2})[^"]*".*?"arrivalDateTime"\s*:\s*"[^"]*T(\d{2}:\d{2})[^"]*".*?"(?:amount|total)"\s*:\s*(\d+(?:\.\d+)?)',
                    raw_str
                )
                for dep, arr, val in matches:
                    dep_h = parse_hour(dep)
                    if 0 <= dep_h <= MAX_OUT_HOUR:
                        price_fmt = f"R$ {float(val):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                        flights.append({
                            "airline": "GOL (API)",
                            "leg": "Ida",
                            "departure": dep,
                            "arrival": arr,
                            "price": price_fmt,
                            "price_num": float(val)
                        })

        # 2ª Tentativa (Fallback): Leitura dos cards renderizados
        if not flights:
            body_text = await page.inner_text("body")
            blocks = re.split(r'\n{2,}', body_text)
            seen = set()
            for block in blocks:
                if "R$" in block and ":" in block:
                    times = re.findall(r'\b\d{2}:\d{2}\b', block)
                    prices = re.findall(r'R\$\s*[\d\.]+(?:,\d{2})?', block)
                    if len(times) >= 2 and prices:
                        dep_h = parse_hour(times[0])
                        if 0 <= dep_h <= MAX_OUT_HOUR:
                            best_price = min(prices, key=extract_price_float)
                            key = (times[0], times[1], best_price)
                            if key not in seen:
                                seen.add(key)
                                flights.append({
                                    "airline": "GOL",
                                    "leg": "Ida",
                                    "departure": times[0],
                                    "arrival": times[1],
                                    "price": best_price.replace("\xa0", " "),
                                    "price_num": extract_price_float(best_price)
                                })

        if not flights:
            await page.screenshot(path="debug_gol.png", full_page=True)
            print("📸 Screenshot salva em debug_gol.png")

    except Exception as e:
        print(f"⚠️ Erro GOL: {e}")
        await page.screenshot(path="debug_gol_error.png")
    finally:
        await page.close()

    return flights


# ------------------------------------------------------------------
# EXECUÇÃO PRINCIPAL
# ------------------------------------------------------------------
async def main():
    print("🚀 Iniciando monitor direto Azul e GOL...")
    try:
        async with async_playwright() as p:
            # headless=False combinado com xvfb-run no GitHub Actions
            browser = await p.chromium.launch(
                headless=False,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-blink-features=AutomationControlled",
                    "--disable-dev-shm-usage",
                    "--window-size=1366,900"
                ]
            )

            context = await browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
                locale="pt-BR",
                timezone_id="America/Sao_Paulo",
                geolocation={"latitude": -22.9068, "longitude": -43.1729},
                permissions=["geolocation"],
                extra_http_headers={"Accept-Language": "pt-BR,pt;q=0.9"},
                viewport={"width": 1366, "height": 900}
            )

            await context.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
            )

            azul_flights = await scrape_azul(context)
            gol_flights = await scrape_gol(context)

            all_results = sorted(
                azul_flights + gol_flights,
                key=lambda x: x["price_num"]
            )

            await context.close()
            await browser.close()

            if all_results:
                msg = f"✈️ Monitor Direto Cias Aéreas: {ORIGIN} -> {DEST}\n"
                msg += f"🗓️ Ida: {DATE_OUT_BR} (até {MAX_OUT_HOUR}h) | Volta: {DATE_IN_BR}\n\n"
                for f in all_results[:12]:
                    msg += f"🏢 Cia: {f['airline']}\n"
                    msg += f"🕒 {f['departure']} -> {f['arrival']} | 💰 {f['price']}\n"
                    msg += "-----------------------------------\n"
                send_telegram_message(msg)
            else:
                send_telegram_message(
                    f"⚠️ Busca concluída nos formulários da Azul e GOL ({ORIGIN} -> {DEST} em {DATE_OUT_BR}), mas nenhum voo até {MAX_OUT_HOUR}h foi retornado. Verifique os screenshots de debug no GitHub Actions."
                )

    except Exception:
        error_msg = f"❌ Erro crítico:\n{traceback.format_exc()[-600:]}"
        print(error_msg)
        send_telegram_message(error_msg)


if __name__ == "__main__":
    asyncio.run(main())
