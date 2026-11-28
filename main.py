import os
import re
import traceback
import asyncio
import requests
from playwright.async_api import async_playwright

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# Parâmetros da viagem
ORIGIN = "RIO"       # Todos os aeroportos do Rio (GIG/SDU)
DEST = "VCP"         # Viracopos (Campinas)
DATE_OUT = "2027-09-28"
DATE_IN = "2027-09-30"
MAX_DEP_HOUR = 10    # Ida até 10:59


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
        response = requests.post(url, json=payload, timeout=15)
        res_data = response.json()
        if response.status_code == 200 and res_data.get("ok"):
            print("✅ Relatório enviado com sucesso ao Telegram!")
        else:
            print(f"❌ Erro Telegram ({response.status_code}): {res_data}")
    except Exception as e:
        print(f"❌ Falha de conexão com Telegram: {e}")


def parse_hour(time_str: str) -> int:
    match = re.search(r'(\d{1,2}):(\d{2})', time_str)
    if not match:
        return -1
    hour = int(match.group(1))
    upper = time_str.upper()
    if 'PM' in upper and hour < 12:
        hour += 12
    elif 'AM' in upper and hour == 12:
        hour = 0
    return hour


def extract_price_value(price_str: str) -> float:
    digits = re.sub(r'[^\d]', '', price_str)
    return float(digits) if digits else float('inf')


async def accept_google_consent(page):
    """Fecha a tela de consentimento de cookies do Google caso apareça em IPs estrangeiros."""
    try:
        consent_btn = page.locator(
            'button:has-text("Aceitar tudo"), button:has-text("Accept all"), form[action*="consent"] button'
        ).first
        if await consent_btn.is_visible(timeout=3000):
            await consent_btn.click()
            await page.wait_for_timeout(2000)
    except Exception:
        pass


# ------------------------------------------------------------------
# 1. SCRAPER: GOOGLE FLIGHTS (Via aria-label estruturado)
# ------------------------------------------------------------------
async def scrape_google_flights(context):
    print("🔎 [1/2] Buscando no Google Flights...")
    flights = []
    url = (
        f"https://www.google.com/travel/flights?"
        f"q=Voos%20de%20{ORIGIN}%20para%20{DEST}%20em%20{DATE_OUT}%20com%20volta%20em%20{DATE_IN}"
        f"&hl=pt-BR&gl=BR&curr=BRL"
    )
    page = await context.new_page()

    try:
        await page.goto(url, wait_until="networkidle", timeout=60000)
        await accept_google_consent(page)

        # Aguarda explicitamente o carregamento de itens de voo com preço em R$
        await page.wait_for_selector('li:has-text("R$")', timeout=20000)
        await page.wait_for_timeout(2500)

        cards = await page.query_selector_all('li')
        seen = set()

        for card in cards:
            try:
                text = await card.inner_text()
                if "R$" not in text or ":" not in text:
                    continue

                # Ignora cards que não representam opções de voo (ex: filtros)
                if not any(word in text.lower() for word in ["direto", "parada", "min", "h "]):
                    continue

                # Captura pares de horários no formato HH:MM
                times = re.findall(r'\b\d{1,2}:\d{2}(?:\s*[AP]M)?\b', text, flags=re.IGNORECASE)
                price_match = re.search(r'R\$\s*[\d\.]+', text)

                if len(times) >= 2 and price_match:
                    dep_time = times[0]
                    arr_time = times[1]
                    dep_hour = parse_hour(dep_time)

                    if 0 <= dep_hour <= MAX_DEP_HOUR:
                        airline = "Outra"
                        for name in ["Azul", "GOL", "LATAM"]:
                            if name.lower() in text.lower():
                                airline = name
                                break

                        price_str = price_match.group(0).replace("\xa0", " ")
                        unique_key = (airline, dep_time, arr_time, price_str)
                        if unique_key not in seen:
                            seen.add(unique_key)
                            flights.append({
                                "source": "Google Flights",
                                "airline": airline,
                                "departure": dep_time,
                                "arrival": arr_time,
                                "price": price_str,
                                "price_num": extract_price_value(price_str)
                            })
            except Exception:
                continue

        if not flights:
            await page.screenshot(path="debug_google_flights.png", full_page=True)
            print("📸 Screenshot salva em debug_google_flights.png (nenhum voo capturado).")

    except Exception as e:
        print(f"⚠️ Aviso Google Flights: {e}")
        await page.screenshot(path="debug_google_flights_error.png")
    finally:
        await page.close()

    return flights


# ------------------------------------------------------------------
# 2. SCRAPER: BUSCA DIRETA AZUL (Deep Link de Pesquisa)
# ------------------------------------------------------------------
async def scrape_azul_direct(context):
    print("🔎 [2/2] Buscando diretamente na Azul (Deep Link)...")
    flights = []
    # URL de deeplink de busca da Azul com origem, destino e datas preenchidos
    url = (
        f"https://www.voeazul.com.br/br/pt/home/selecao-voo?"
        f"c[0].ds={ORIGIN}&c[0].std={DATE_OUT}&c[0].as={DEST}"
        f"&c[1].ds={DEST}&c[1].std={DATE_IN}&c[1].as={ORIGIN}"
        f"&p[0].t=ADT&p[0].c=1&p[0].cp=false&f.dl=3&f.dr=3&cc=BRL"
    )
    page = await context.new_page()

    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        # Aguarda os cards de tarifa da Azul renderizarem
        await page.wait_for_selector('[class*="flight"], [data-test*="flight"], :text("R$")', timeout=25000)
        await page.wait_for_timeout(4000)

        body_text = await page.inner_text("body")
        # Divide em blocos que contenham horários e valores em R$
        blocks = re.split(r'\n{2,}', body_text)
        seen = set()

        for block in blocks:
            if "R$" in block and ":" in block:
                times = re.findall(r'\b\d{2}:\d{2}\b', block)
                prices = re.findall(r'R\$\s*[\d\.]+(?:,\d{2})?', block)
                if len(times) >= 2 and prices:
                    dep_hour = parse_hour(times[0])
                    if 0 <= dep_hour <= MAX_DEP_HOUR:
                        # Pega o menor preço do card (tarifa Light/Azul)
                        best_price = min(prices, key=extract_price_value)
                        key = (times[0], times[1], best_price)
                        if key not in seen:
                            seen.add(key)
                            flights.append({
                                "source": "Azul Direto",
                                "airline": "Azul",
                                "departure": times[0],
                                "arrival": times[1],
                                "price": best_price.replace("\xa0", " "),
                                "price_num": extract_price_value(best_price)
                            })

        if not flights:
            await page.screenshot(path="debug_azul.png", full_page=True)
            print("📸 Screenshot salva em debug_azul.png.")

    except Exception as e:
        print(f"⚠️ Aviso Azul Direto: {e}")
        await page.screenshot(path="debug_azul_error.png")
    finally:
        await page.close()

    return flights


# ------------------------------------------------------------------
# EXECUÇÃO PRINCIPAL
# ------------------------------------------------------------------
async def main():
    print("🚀 Iniciando monitor de voos...")
    all_results = []

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-blink-features=AutomationControlled",
                    "--disable-dev-shm-usage"
                ]
            )

            # Força idioma, fuso horário e geolocalização do Brasil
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
                extra_http_headers={"Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8"},
                viewport={"width": 1366, "height": 900}
            )

            # Remove propriedade navigator.webdriver para evitar bloqueio simples
            await context.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
            )

            gf_flights = await scrape_google_flights(context)
            azul_flights = await scrape_azul_direct(context)

            all_results = sorted(
                gf_flights + azul_flights,
                key=lambda x: x["price_num"]
            )

            await context.close()
            await browser.close()

            print(f"\n📊 Total de voos encontrados: {len(all_results)}")

            if all_results:
                msg = f"✈️ Monitor de Voos: {ORIGIN} -> {DEST}\n"
                msg += f"🗓️ Ida: {DATE_OUT} (até {MAX_DEP_HOUR}h) | Volta: {DATE_IN}\n\n"
                for f in all_results[:10]:
                    msg += f"📌 {f['source']} | Cia: {f['airline']}\n"
                    msg += f"🕒 {f['departure']} -> {f['arrival']} | 💰 {f['price']}\n"
                    msg += "-----------------------------------\n"
                send_telegram_message(msg)
            else:
                send_telegram_message(
                    f"⚠️ Busca concluída ({ORIGIN} -> {DEST} em {DATE_OUT}), mas nenhum voo até {MAX_DEP_HOUR}h foi retornado. Verifique os screenshots de debug no GitHub Actions."
                )

    except Exception:
        error_msg = f"❌ Erro crítico na execução:\n{traceback.format_exc()[-600:]}"
        print(error_msg)
        send_telegram_message(error_msg)


if __name__ == "__main__":
    asyncio.run(main())
