import gzip
import os
import re
import sqlite3
from collections import Counter
from dotenv import load_dotenv

load_dotenv()

CAMINHO_DB = os.getenv("CAMINHO_DB", "./src/db/controle_fila.db")
CAMINHO_BRONZE = os.getenv("CAMINHO_DRIVE_BRONZE", "./dados_bronze")

MAPA_TARGETING = {
    "PENDING": "Não Respondida",
    "ANSWERED": "Respondida",
    "REPLY": "Em Réplica",
    "SOLVED": "Resolvido",
    "NOT_SOLVED": "Não Resolvido",
}

MAPA_DOM = {
    "não respondida": "Não Respondida",
    "respondida": "Respondida",
    "em réplica": "Em Réplica",
    "resolvido": "Resolvido",
    "não resolvido": "Não Resolvido",
}

STATUS_FINAIS = {"Resolvido", "Não Resolvido", "Desativada"}

RE_TARGETING = re.compile(r'\{"key":"status","value":"([^"]+)"\}')
RE_DOM = re.compile(r'data-testid="complaint-mobile-status"[^>]*>([^<]+)<')
RE_TITLE = re.compile(r"<title>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def mapear_arquivos_mais_recentes(pasta_base):
    arquivos = {}
    for raiz, _, nomes in os.walk(pasta_base):
        for nome in nomes:
            if not nome.endswith(".html.gz"):
                continue
            sem_ext = nome.removesuffix(".html.gz")
            if "_" not in sem_ext:
                continue

            _, hash_url = sem_ext.split("_", 1)
            caminho = os.path.join(raiz, nome)
            rel = os.path.relpath(caminho, pasta_base).replace("\\", "/")
            chave_ordem = (rel, os.path.getmtime(caminho))

            if hash_url not in arquivos or chave_ordem > arquivos[hash_url][0]:
                arquivos[hash_url] = (chave_ordem, caminho)

    return {h: dados[1] for h, dados in arquivos.items()}


def detectar_status(html):
    m_title = RE_TITLE.search(html)
    titulo = m_title.group(1).strip().lower() if m_title else ""

    if "reclamação desativada" in titulo or "página não encontrada" in titulo:
        return "Desativada", titulo

    m_tgt = RE_TARGETING.search(html)
    if m_tgt and m_tgt.group(1) in MAPA_TARGETING:
        return MAPA_TARGETING[m_tgt.group(1)], titulo

    m_dom = RE_DOM.search(html)
    if m_dom:
        texto = m_dom.group(1).strip().lower()
        if texto in MAPA_DOM:
            return MAPA_DOM[texto], titulo

    return None, titulo


def sincronizar():
    mais_recentes = mapear_arquivos_mais_recentes(CAMINHO_BRONZE)
    print(f"Arquivos únicos encontrados na bronze: {len(mais_recentes)}")

    con = sqlite3.connect(CAMINHO_DB)
    cur = con.cursor()

    cur.execute("SELECT hash_url, status_reclamacao FROM fila_reclamacoes")
    banco_atual = dict(cur.fetchall())

    atualizados = 0
    sem_status = 0
    amostra_sem_status = []
    contagem_detectada = Counter()

    for hash_url, caminho in mais_recentes.items():
        if hash_url not in banco_atual:
            continue

        try:
            with gzip.open(caminho, "rt", encoding="utf-8", errors="ignore") as f:
                html = f.read()
        except Exception as e:
            print(f"erro ao ler {caminho}: {e}")
            continue

        novo_status, titulo = detectar_status(html)
        if not novo_status:
            sem_status += 1
            if len(amostra_sem_status) < 5:
                amostra_sem_status.append((os.path.basename(caminho), titulo[:80]))
            continue

        contagem_detectada[novo_status] += 1

        if banco_atual[hash_url] != novo_status:
            if novo_status in STATUS_FINAIS:
                cur.execute(
                    "UPDATE fila_reclamacoes SET status_reclamacao = ?, precisa_baixar = 0 WHERE hash_url = ?",
                    (novo_status, hash_url),
                )
            else:
                cur.execute(
                    "UPDATE fila_reclamacoes SET status_reclamacao = ? WHERE hash_url = ?",
                    (novo_status, hash_url),
                )
            atualizados += 1

    con.commit()

    print(f"\nRegistros atualizados no banco: {atualizados}")
    print(f"HTMLs sem status identificado: {sem_status}")
    if amostra_sem_status:
        print("Amostra sem status:", amostra_sem_status)

    print("\nNovo resumo do banco:")
    for row in cur.execute(
        "SELECT status_reclamacao, precisa_baixar, COUNT(*) FROM fila_reclamacoes "
        "GROUP BY status_reclamacao, precisa_baixar ORDER BY COUNT(*) DESC"
    ):
        print(row)

    con.close()


if __name__ == "__main__":
    sincronizar()