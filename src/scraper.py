import asyncio
import random
import os
import re
import gzip
from datetime import datetime
from playwright.async_api import async_playwright
from seleniumbase import sb_cdp
from src.db import db_manager
from dotenv import load_dotenv

load_dotenv()

MAPA_STATUS_TARGETING = {
    "PENDING": "Não Respondida",
    "ANSWERED": "Respondida",
    "REPLY": "Em Réplica",
    "SOLVED": "Resolvido",
    "NOT_SOLVED": "Não Resolvido",
}

MAPA_STATUS_DOM = {
    "não respondida": "Não Respondida",
    "respondida": "Respondida",
    "em réplica": "Em Réplica",
    "resolvido": "Resolvido",
    "não resolvido": "Não Resolvido",
}

RE_STATUS_TARGETING = re.compile(r'\{"key":"status","value":"([^"]+)"\}')
RE_STATUS_DOM = re.compile(r'data-testid="complaint-mobile-status"[^>]*>([^<]+)<')


def extrair_status_html(html):
    m = RE_STATUS_TARGETING.search(html)
    if m and m.group(1) in MAPA_STATUS_TARGETING:
        return MAPA_STATUS_TARGETING[m.group(1)]

    m = RE_STATUS_DOM.search(html)
    if m:
        texto = m.group(1).strip().lower()
        return MAPA_STATUS_DOM.get(texto)

    return None


def salvar_camada_bronze(html, empresa, hash_url):
    # salva o HTML compactado em GZIP (em thread separada)
    hoje = datetime.now()
    caminho_base = os.getenv("CAMINHO_DRIVE_BRONZE", "./dados_bronze")
    caminho_pasta = os.path.join(caminho_base, hoje.strftime("%Y"), hoje.strftime("%m"), hoje.strftime("%d"))
    os.makedirs(caminho_pasta, exist_ok=True)

    nome_arquivo = f"{empresa}_{hash_url}.html.gz"
    caminho_completo = os.path.join(caminho_pasta, nome_arquivo)

    with gzip.open(caminho_completo, 'wt', encoding='utf-8') as f:
        f.write(html)
    print(f"[{empresa.upper()}] Arquivo salvo: {nome_arquivo}")


async def processar_reclamacao(context, semaforo, item, estatisticas, max_erros_seguidos=6):
    hash_url, empresa, url_completa = item

    async with semaforo:
        if estatisticas["erros_seguidos"] >= max_erros_seguidos:
            return

        await asyncio.sleep(random.uniform(1.5, 4.0))

        pagina = await context.new_page()
        try:
            print(f"[{empresa.upper()}] Acessando: {hash_url}")
            await pagina.goto(url_completa, wait_until="domcontentloaded", timeout=60000)

            titulo_pagina = (await pagina.title()).lower()  # tenta ver se está desativada pelo titulo
            if "reclamação desativada" in titulo_pagina or "página não encontrada" in titulo_pagina:
                print(f"[{empresa.upper()}] aviso: reclamação desativada pelo título ({hash_url}).")
                html_bruto = await pagina.content()
                await asyncio.to_thread(salvar_camada_bronze, html_bruto, empresa, hash_url)
                await db_manager.marcar_como_desativada(hash_url)
                estatisticas["baixados"] += 1
                estatisticas["erros_seguidos"] = 0
                return

            try:  # anuncios
                seletor_anuncio = 'button[data-ra-ads-interstitial-close]'
                await pagina.wait_for_selector(seletor_anuncio, timeout=2500)
                await pagina.click(seletor_anuncio)
                await asyncio.sleep(0.5)
            except:
                pass

            try:
                await pagina.wait_for_selector('[data-testid="complaint-description"]', timeout=20000)
                html_bruto = await pagina.content()
                status_atual = extrair_status_html(html_bruto)

                await asyncio.to_thread(salvar_camada_bronze, html_bruto, empresa, hash_url)
                await db_manager.atualizar_pos_download(hash_url, status_atual)
                estatisticas["baixados"] += 1
                estatisticas["erros_seguidos"] = 0

            except Exception:
                titulo_pos = (await pagina.title()).lower()
                try:
                    texto_visivel = (await pagina.locator('body').inner_text()).lower()
                except:
                    texto_visivel = ""

                frases_inativas = [
                    "reclamação desativada",
                    "página não encontrada"
                ]

                if any(f in titulo_pos for f in frases_inativas) or any(f in texto_visivel for f in frases_inativas):
                    print(f"[{empresa.upper()}] aviso: reclamação desativada ({hash_url}).")
                    html_bruto = await pagina.content()
                    await asyncio.to_thread(salvar_camada_bronze, html_bruto, empresa, hash_url)
                    await db_manager.marcar_como_desativada(hash_url)
                    estatisticas["baixados"] += 1
                    estatisticas["erros_seguidos"] = 0
                else:
                    raise Exception("timeout ao carregar descrição (Falso Positivo evitado, mantida na fila).")

        except Exception as e:
            print(f"[{empresa.upper()}] Falha em {hash_url}: {e}")
            estatisticas["erros"] += 1
            estatisticas["erros_seguidos"] += 1

        finally:
            await pagina.close()
            await asyncio.sleep(random.uniform(5.0, 9.0))


def _iniciar_sb():
    return sb_cdp.Chrome(locale="pt-BR", headless=False)


async def consumir_fila_async(limite_abas_simultaneas=3, itens=None, max_erros_seguidos=6):
    # consome a fila do banco em lotes, usando multiplas abas controladas por semáforo
    estatisticas = {"baixados": 0, "erros": 0, "erros_seguidos": 0}

    reclamacoes_pendentes = itens if itens is not None else await db_manager.obter_pendentes()
    if not reclamacoes_pendentes:
        print("Fila vazia! Nenhuma reclamação pendente.")
        return estatisticas

    print(f"Encontradas {len(reclamacoes_pendentes)} reclamações na fila. Iniciando Scraper")

    tamanho_batch = 15
    semaforo = asyncio.Semaphore(limite_abas_simultaneas)

    for i in range(0, len(reclamacoes_pendentes), tamanho_batch):
        if estatisticas["erros_seguidos"] >= max_erros_seguidos:
            print(f"\nParando execução: {max_erros_seguidos} erros seguidos (possível bloqueio).")
            break

        lote_atual = reclamacoes_pendentes[i:i + tamanho_batch]
        numero_lote = (i // tamanho_batch) + 1
        print(f"\n--- BATCH {numero_lote} (Itens {i+1} a {i+len(lote_atual)} de {len(reclamacoes_pendentes)}) ---")

        sb = await asyncio.to_thread(_iniciar_sb)
        endpoint_url = sb.get_endpoint_url()

        try:
            async with async_playwright() as p:
                browser = await p.chromium.connect_over_cdp(endpoint_url)
                context = browser.contexts[0]

                tarefas = [
                    processar_reclamacao(context, semaforo, item, estatisticas, max_erros_seguidos)
                    for item in lote_atual
                ]
                await asyncio.gather(*tarefas)

                await browser.close()
        finally:
            try:
                await asyncio.to_thread(sb.driver.quit)
            except:
                pass

        if estatisticas["erros_seguidos"] >= max_erros_seguidos:
            print(f"\nParando execução: {max_erros_seguidos} erros seguidos (possível bloqueio).")
            break

        if i + tamanho_batch < len(reclamacoes_pendentes):
            tempo_descanso = random.uniform(20.0, 30.0)
            print(f"\nBatch {numero_lote} concluído. Descansando navegador por {tempo_descanso:.1f}s...")
            await asyncio.sleep(tempo_descanso)

    return estatisticas