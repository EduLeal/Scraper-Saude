import asyncio
from src.db import db_manager
from src.scraper import consumir_fila_async
from src.aux_scripts.gerador_relatorio import enviar_resumo_diario

LIMITE_POR_RODADA = 500
TOTAL_RODADAS = 10
PAUSA_ENTRE_RODADAS_MIN = 10
HORAS_MINIMAS = 24
INCLUIR_PENDENTES = True


async def rodar_revisita():
    print("Iniciando fluxo de revisita...")
    await db_manager.configurar_banco()

    total_baixados = 0
    total_erros = 0

    for rodada in range(1, TOTAL_RODADAS + 1):
        print(f"\n=== RODADA {rodada}/{TOTAL_RODADAS} ===")
        itens = await db_manager.obter_para_revisita(
            limite=LIMITE_POR_RODADA,
            horas_minimas=HORAS_MINIMAS,
            incluir_pendentes=INCLUIR_PENDENTES,
        )
        print(f"Selecionados {len(itens)} itens.")

        if not itens:
            print("Nenhum item elegivel restante.")
            break

        stats = await consumir_fila_async(
            limite_abas_simultaneas=3,
            itens=itens,
            max_erros_seguidos=6,
        )
        total_baixados += stats["baixados"]
        total_erros += stats["erros"]

        if stats["erros_seguidos"] >= 6:
            print("Encerrando rodadas por trava de erros seguidos.")
            break

        if rodada < TOTAL_RODADAS:
            print(f"Pausa de {PAUSA_ENTRE_RODADAS_MIN} min antes da proxima rodada...")
            await asyncio.sleep(PAUSA_ENTRE_RODADAS_MIN * 60)

    enviar_resumo_diario(
        qtd_novos_links=0,
        qtd_baixados=total_baixados,
        qtd_erros=total_erros,
    )
    print(f"Revisita finalizada. Total baixados: {total_baixados} | Erros: {total_erros}")

if __name__ == "__main__":
    asyncio.run(rodar_revisita())