import asyncio
from src.db import db_manager
from src.crawler import varrer_txt_async
from src.scraper import consumir_fila_async
from src.aux_scripts.gerador_relatorio import enviar_resumo_diario

async def pipeline_diario():
    print("=== PIPELINE ASSÍNCRONA INICIADA ===")
    
    await db_manager.configurar_banco()
    
    #await db_manager.resetar_falsos_desativados()
    
    print("\n--- PARTE 1: CRAWLER ---")
    stats_crawler = await varrer_txt_async("urls.txt", paginas_por_empresa=50)
    
    print("\n--- PARTE 2: SCRAPER ---")
    stats_scraper = await consumir_fila_async(limite_abas_simultaneas=3)
    
    total_erros = stats_crawler["erros"] + stats_scraper["erros"]
    
    print("\n--- PARTE 3: REPORT ---")
    enviar_resumo_diario(
        qtd_novos_links=stats_crawler["novos"],
        qtd_baixados=stats_scraper["baixados"],
        qtd_erros=total_erros
    )
    
    print("\n=== PIPELINE FINALIZADA ===")

if __name__ == "__main__":
    asyncio.run(pipeline_diario())