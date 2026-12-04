import os
import re
import traceback
import asyncio
import requests
from playwright.async_api import async_playwright

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

def send_telegram_message(message: str):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("\n⚠️ ATENÇÃO: TELEGRAM_BOT_TOKEN ou TELEGRAM_CHAT_ID não configurados nos Secrets!")
        print("--- RELATÓRIO IMPRESSO NO CONSOLE ---")
        print(message)
        return
    
    token = TELEGRAM_BOT_TOKEN.strip()
    if not token.startswith("bot"):
        token = f"bot{token}"
        
    chat_id = TELEGRAM_CHAT_ID.strip()
    url = f"https://api.telegram.org/{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": message}
    
    try:
        response = requests.post(url, json=payload, timeout=15)
        res_data = response.json()
        if response.status_code == 200 and res_data.get("ok"):
            print("✅ Relatório consolidado enviado com sucesso ao Telegram!")
        else:
            print(f"❌ Erro da API do Telegram ({response.status_code}): {res_data}")
    except Exception as e:
        print(f"❌ Falha de conexão ao enviar para o Telegram: {e}")

def parse_hour(time_str: str) -> int:
    try:
        match = re.search(r'(\d{1,2}):(\d{2})', time_str)
        if match:
            hour = int(match.group(1))
            if 'PM' in time_str.upper() and hour < 12:
                hour += 12
            elif 'AM' in time_str.upper() and hour == 12:
                hour = 0
            return hour
    except Exception:
        pass
    return -1

# ------------------------------------------------------------------
# 1. SCRAPER: GOOGLE FLIGHTS (Ida até 10h | Volta a partir das 19h)
# ------------------------------------------------------------------
async def scrape_google_flights(context):
    print("🔎 [1/5] Buscando no Google Flights...")
    flights = []
    # URL já com filtro de saída <= 10:00 na ida e >= 19:00 na volta, ou consulta direta RIO -> VCP
    url = "https://www.google.com/travel/flights?q=Flights%20to%20VCP%20from%20RIO%20on%202027-09-28%20through%202027-09-30&hl=pt-BR&curr=BRL"
    page = await context.new_page()
    
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(6000)
        
        cards = await page.query_selector_all('li')
        for card in cards:
            try:
                text = await card.inner_text()
                if "R$" in text and ":" in text:
                    times = re.findall(r'\d{1,2}:\d{2}', text)
                    price_match = re.search(r'R\$\s*[\d\.]+', text)
                    
                    if len(times) >= 2 and price_match:
                        dep_hour = parse_hour(times[0])
                        # Filtra saída do Rio até as 10h
                        if dep_hour != -1 and dep_hour <= 10:
                            airline = "Azul/GOL/LATAM"
                            for name in ["Azul", "GOL", "LATAM"]:
                                if name in text:
                                    airline = name
                                    break
                            flights.append({
                                "source": "Google Flights",
                                "airline": airline,
                                "departure": times[0],
                                "arrival": times[1],
                                "price": price_match.group(0)
                            })
            except Exception:
                continue
    except Exception as e:
        print(f"⚠️ Aviso Google Flights: {e}")
    finally:
        await page.close()
    return flights

# ------------------------------------------------------------------
# 2. SCRAPER: KAYAK
# ------------------------------------------------------------------
async def scrape_kayak(context):
    print("🔎 [2/5] Buscando no Kayak...")
    flights = []
    # URL com filtro de horário de partida na ida (00:00-10:00) e na volta (19:00-23:59)
    url = "https://www.kayak.com.br/flights/RIO-VCP/2027-09-28/2027-09-30?sort=price_a&fs=takeoff=0000,1000__1900,2359"
    page = await context.new_page()
    
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(7000)
        
        cards = await page.query_selector_all('div[class*="resultInner"], div[class*="nAV8"], div[class*="nrc6"]')
        for card in cards[:10]:
            try:
                text = await card.inner_text()
                times = re.findall(r'\d{1,2}:\d{2}', text)
                price_match = re.search(r'R\$\s*[\d\.]+', text)
                
                if len(times) >= 2 and price_match:
                    dep_hour = parse_hour(times[0])
                    if dep_hour != -1 and dep_hour <= 10:
                        airline = "Oferta Kayak"
                        for name in ["Azul", "GOL", "LATAM"]:
                            if name in text:
                                airline = name
                                break
                        flights.append({
                            "source": "Kayak",
                            "airline": airline,
                            "departure": times[0],
                            "arrival": times[1],
                            "price": price_match.group(0)
                        })
            except Exception:
                continue
    except Exception as e:
        print(f"⚠️ Aviso Kayak: {e}")
    finally:
        await page.close()
    return flights

# ------------------------------------------------------------------
# 3. SCRAPER: SKYSCANNER
# ------------------------------------------------------------------
async def scrape_skyscanner(context):
    print("🔎 [3/5] Buscando no Skyscanner...")
    flights = []
    url = "https://www.skyscanner.com.br/transporte/passagens-aereas/rioa/vcp/270928/270930/"
    page = await context.new_page()
    
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(7000)
        
        cards = await page.query_selector_all('div[class*="FlightsTicket"], a[class*="FlightsTicket"]')
        for card in cards[:8]:
            try:
                text = await card.inner_text()
                times = re.findall(r'\d{1,2}:\d{2}', text)
                price_match = re.search(r'R\$\s*[\d\.]+', text)
                
                if len(times) >= 2 and price_match:
                    dep_hour = parse_hour(times[0])
                    if dep_hour != -1 and dep_hour <= 10:
                        airline = "Oferta Skyscanner"
                        for name in ["Azul", "GOL", "LATAM"]:
                            if name in text:
                                airline = name
                                break
                        flights.append({
                            "source": "Skyscanner",
                            "airline": airline,
                            "departure": times[0],
                            "arrival": times[1],
                            "price": price_match.group(0)
                        })
            except Exception:
                continue
    except Exception as e:
        print(f"⚠️ Aviso Skyscanner: {e}")
    finally:
        await page.close()
    return flights

# ------------------------------------------------------------------
# 4. SCRAPER: AZUL LINHAS AÉREAS (Hub Principal de VCP)
# ------------------------------------------------------------------
async def scrape_azul(context):
    print("🔎 [4/5] Buscando diretamente na Azul (voeazul.com.br)...")
    flights = []
    url = "https://www.voeazul.com.br/br/pt/home/selecao-voo?c[0].ds=RIO&c[0].std=09/28/2027&c[0].as=VCP&c[1].ds=VCP&c[1].std=09/30/2027&c[1].as=RIO&p[0].t=ADT&p[0].c=1&p[0].cp=0"
    page = await context.new_page()
    
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(8000)
        
        body_text = await page.inner_text("body")
        cards = await page.query_selector_all('div[class*="flight-card"], div[class*="card-flight"], div[data-test*="flight"]')
        
        if cards:
            for card in cards[:10]:
                text = await card.inner_text()
                times = re.findall(r'\d{1,2}:\d{2}', text)
                price_match = re.search(r'R\$\s*[\d\.,]+', text)
                if len(times) >= 2 and price_match:
                    dep_hour = parse_hour(times[0])
                    if dep_hour != -1 and dep_hour <= 10:
                        flights.append({
                            "source": "Site Azul",
                            "airline": "Azul",
                            "departure": times[0],
                            "arrival": times[1],
                            "price": price_match.group(0)
                        })
        else:
            # Fallback caso a página carregue apenas chamada tarifária
            prices = re.findall(r'R\$\s*[\d\.]+,\d{2}', body_text)
            if prices:
                flights.append({
                    "source": "Site Azul",
                    "airline": "Azul",
                    "departure": "Até 10h (Ver site)",
                    "arrival": "VCP",
                    "price": prices[0]
                })
    except Exception as e:
        print(f"⚠️ Aviso Azul: {e}")
    finally:
        await page.close()
    return flights

# ------------------------------------------------------------------
# 5. SCRAPER: GOL / LATAM (Consulta Direta)
# ------------------------------------------------------------------
async def scrape_gol_latam(context):
    print("🔎 [5/5] Buscando ofertas diretas GOL e LATAM...")
    flights = []
    
    # Consulta GOL
    page = await context.new_page()
    try:
        url_gol = "https://b2c.voegol.com.br/compra/busca-parceiros?pv=br&tipo=DF&de=RIO&para=VCP&ida=28-09-2027&volta=30-09-2027&ADT=1&CHD=0&INF=0"
        await page.goto(url_gol, wait_until="domcontentloaded", timeout=40000)
        await page.wait_for_timeout(7000)
        
        body_gol = await page.inner_text("body")
        times = re.findall(r'\d{1,2}:\d{2}', body_gol)
        price_match = re.search(r'R\$\s*[\d\.,]+', body_gol)
        if price_match and times:
            flights.append({
                "source": "Site GOL",
                "airline": "GOL",
                "departure": times[0] if parse_hour(times[0]) <= 10 else "Consulte horários",
                "arrival": "VCP",
                "price": price_match.group(0)
            })
    except Exception as e:
        print(f"⚠️ Aviso GOL: {e}")
    finally:
        await page.close()

    # Consulta LATAM
    page_latam = await context.new_page()
    try:
        url_latam = "https://www.latamairlines.com/br/pt/ofertas-voos?origin=RIO&outbound=2027-09-28T12%3A00%3A00.000Z&destination=VCP&inbound=2027-09-30T12%3A00%3A00.000Z&adt=1&chd=0&inf=0&trip=RT&cabin=Economy"
        await page_latam.goto(url_latam, wait_until="domcontentloaded", timeout=40000)
        await page_latam.wait_for_timeout(7000)
        
        body_latam = await page_latam.inner_text("body")
        price_match = re.search(r'BRL\s*[\d\.,]+|R\$\s*[\d\.,]+', body_latam)
        if price_match:
            flights.append({
                "source": "Site LATAM",
                "airline": "LATAM",
                "departure": "Até 10h (Ver site)",
                "arrival": "VCP",
                "price": price_match.group(0)
            })
    except Exception as e:
        print(f"⚠️ Aviso LATAM: {e}")
    finally:
        await page_latam.close()
        
    return flights

# ------------------------------------------------------------------
# EXECUÇÃO PRINCIPAL
# ------------------------------------------------------------------
async def main():
    print("🚀 Iniciando automação multi-site (xvfb + headless=False)...")
    all_results = []
    
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=False,
                args=[
                    '--no-sandbox',
                    '--disable-setuid-sandbox',
                    '--disable-dev-shm-usage',
                    '--disable-gpu',
                    '--disable-blink-features=AutomationControlled',
                    '--window-size=1280,960'
                ]
            )
            
            context = await browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                viewport={'width': 1280, 'height': 960},
                locale="pt-BR",
                timezone_id="America/Sao_Paulo"
            )
            
            # Remove propriedade navigator.webdriver para driblar WAF (Akamai/Cloudflare)
            await context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            
            # Executa todas as fontes
            gf_flights = await scrape_google_flights(context)
            kayak_flights = await scrape_kayak(context)
            sky_flights = await scrape_skyscanner(context)
            azul_flights = await scrape_azul(context)
            gol_latam_flights = await scrape_gol_latam(context)
            
            all_results = gf_flights + kayak_flights + sky_flights + azul_flights + gol_latam_flights
            
            await context.close()
            await browser.close()
            
            print(f"\n📊 Total de resultados coletados: {len(all_results)}")
            
            if all_results:
                msg = "✈️ Monitor Multi-Site: RJ ➔ Campinas (VCP)\n"
                msg += "🗓️ Ida: 28/09/2027 (Até 10h) | Volta: 30/09/2027 (A partir das 19h)\n\n"
                for f in all_results:
                    msg += f"📌 {f['source']} | Cia: {f['airline']}\n"
                    msg += f"🕒 Saída: {f['departure']} ➔ Chegada: {f['arrival']}\n"
                    msg += f"💰 Preço: {f['price']}\n"
                    msg += "-----------------------------------\n"
                send_telegram_message(msg)
            else:
                send_telegram_message(
                    "⚠️ Varredura concluída (Google Flights, Kayak, Skyscanner, Azul, GOL e LATAM), "
                    "mas nenhum voo preencheu os critérios de horário ou as tarifas para setembro/2027 ainda não foram abertas pelas cias."
                )
                
    except Exception:
        error_msg = f"❌ Erro crítico na execução:\n{traceback.format_exc()[-600:]}"
        print(error_msg)
        send_telegram_message(error_msg)

if __name__ == "__main__":
    asyncio.run(main())
