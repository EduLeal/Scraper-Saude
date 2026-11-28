import asyncio
import random
import os
from playwright.async_api import async_playwright
from seleniumbase import sb_cdp
from dotenv import load_dotenv
from src.db import db_manager

load_dotenv()

def _iniciar_sb():
    return sb_cdp.Chrome(locale="pt-BR", headless=False)

async def extrair_dados_da_pagina(pagina, empresa):
    #extrai os links e status da página usando <article>
    novos_links = 0
    erros = 0

    print(f"[{empresa.upper()}] analisando página...")
    try:
        seletor_link = f'article a[href^="/{empresa}/"], a[href^="/{empresa}/"]'
        
        await pagina.wait_for_selector(seletor_link, state="attached", timeout=30000)
        
        endereco_base = os.getenv("ENDERECO_BASE_CRAWLER")
        if not endereco_base:
            raise ValueError("variavel nao definida no .env")
        
        artigos = await pagina.locator('article').all()
        
        if artigos:
            for artigo in artigos:
                link_loc = artigo.locator(f'a[href^="/{empresa}/"]').first
                if await link_loc.count() == 0:
                    continue
                    
                href = await link_loc.get_attribute('href')
                if not href or '_' not in href:
                    continue
                
                url_reclamacao = f"{endereco_base.rstrip('/')}/{href.lstrip('/')}"
                try:
                    hash_url = href.strip('/').split('_')[-1]
                    if len(hash_url) < 10:
                        continue
                except Exception:
                    continue
                
                try:
                    badge = artigo.locator('[data-slot="badge"]').first
                    if await badge.count() > 0:
                        texto_elemento = (await badge.inner_text()).lower()
                    else:
                        texto_elemento = (await artigo.inner_text()).lower()
                except Exception:
                    texto_elemento = ""

                status = "Pendente"
                if "não respondida" in texto_elemento:
                    status = "Não Respondida"
                elif "em réplica" in texto_elemento or "réplica" in texto_elemento:
                    status = "Em Réplica"
                elif "não resolvido" in texto_elemento or "não resolvida" in texto_elemento: 
                    status = "Não Resolvido"
                elif "respondida" in texto_elemento:
                    status = "Respondida"
                elif "resolvido" in texto_elemento or "resolvida" in texto_elemento:
                    status = "Resolvido"
                    
                inserido = await db_manager.inserir_ou_atualizar_fila(hash_url, empresa, url_reclamacao, status)
                novos_links += inserido
        else:
            elementos_links = await pagina.locator(f'a[href^="/{empresa}/"]').all()
            hashes_vistos = set()
            
            for elemento in elementos_links:
                href = await elemento.get_attribute('href')
                if not href or '_' not in href:
                    continue
                
                try:
                    hash_url = href.strip('/').split('_')[-1]
                    if len(hash_url) < 10 or hash_url in hashes_vistos:
                        continue
                    hashes_vistos.add(hash_url)
                except Exception:
                    continue
                
                url_reclamacao = f"{endereco_base.rstrip('/')}/{href.lstrip('/')}"
                status = "Pendente"
                try:
                    texto_elemento = (await elemento.locator('xpath=../../..').inner_text()).lower()
                except Exception:
                    texto_elemento = (await elemento.inner_text()).lower()
                
                if "não respondida" in texto_elemento:
                    status = "Não Respondida"
                elif "em réplica" in texto_elemento or "réplica" in texto_elemento:
                    status = "Em Réplica"
                elif "não resolvido" in texto_elemento or "não resolvida" in texto_elemento: 
                    status = "Não Resolvido"
                elif "respondida" in texto_elemento:
                    status = "Respondida"
                elif "resolvido" in texto_elemento or "resolvida" in texto_elemento:
                    status = "Resolvido"
                    
                inserido = await db_manager.inserir_ou_atualizar_fila(hash_url, empresa, url_reclamacao, status)
                novos_links += inserido
                
    except Exception as e:
        print(f"[{empresa.upper()}] falha ao extrair a página: {e}")
        erros += 1

    return novos_links, erros

async def processar_empresa(context, semaforo_nav, url_base, total_paginas, delay_inicial=0):
    #processa as páginas de uma empresa em aba isolada
    await asyncio.sleep(delay_inicial)
    
    partes_url = url_base.strip('/').split('/')
    empresa = partes_url[4] if len(partes_url) > 4 else "desconhecida"
    
    print(f"\n=== [CRAWLER] Iniciando empresa: {empresa.upper()} ===")
    
    pagina = await context.new_page()
    estatisticas = {"novos": 0, "erros": 0}
    
    try:
        for numero_pagina in range(1, total_paginas + 1):
            url_paginada = f"{url_base}?pagina={numero_pagina}"
            
            async with semaforo_nav:
                print(f"[{empresa.upper()}] Página {numero_pagina}/{total_paginas} acessando...")
                try:
                    await pagina.goto(url_paginada, wait_until="domcontentloaded", timeout=60000)
                    await asyncio.sleep(random.uniform(2.5, 4.5))
                    
                    qtd_novos, qtd_erros = await extrair_dados_da_pagina(pagina, empresa)
                    estatisticas["novos"] += qtd_novos
                    estatisticas["erros"] += qtd_erros
                    
                except Exception as e:
                    print(f"[{empresa.upper()}] Erro ao processar a página {numero_pagina}: {e}")
                    estatisticas["erros"] += 1
            
            if numero_pagina < total_paginas:
                tempo_espera = random.uniform(6.0, 10.0)
                print(f"[{empresa.upper()}] Aguardando {tempo_espera:.1f}s para próxima página...")
                await asyncio.sleep(tempo_espera)
                
    finally:
        await pagina.close()
        print(f"=== [CRAWLER] Finalizado: {empresa.upper()} ===")
        
    return estatisticas

async def varrer_txt_async(caminho_txt, paginas_por_empresa=1):
    total_estatisticas = {"novos": 0, "erros": 0}
    
    if not os.path.exists(caminho_txt):
        print("Arquivo de URLs inexistente.")
        return total_estatisticas
        
    with open(caminho_txt, "r", encoding="utf-8") as arquivo:
        urls_alvo = [linha.strip() for linha in arquivo.readlines() if linha.strip()]
        
    if not urls_alvo:
        return total_estatisticas

    sb = await asyncio.to_thread(_iniciar_sb)
    endpoint_url = sb.get_endpoint_url()
    
    try:
        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp(endpoint_url)
            context = browser.contexts[0]
            
            semaforo_nav = asyncio.Semaphore(2)
            
            tarefas = [
                processar_empresa(context, semaforo_nav, url, paginas_por_empresa, delay_inicial=idx * 3.0) 
                for idx, url in enumerate(urls_alvo)
            ]
            
            resultados = await asyncio.gather(*tarefas)
            
            for res in resultados:
                total_estatisticas["novos"] += res["novos"]
                total_estatisticas["erros"] += res["erros"]
                
            await browser.close()
    finally:
        try:
            await asyncio.to_thread(sb.driver.quit)
        except Exception:
            pass
            
    return total_estatisticas