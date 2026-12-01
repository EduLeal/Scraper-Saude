import gzip
import html
import json
import os
import re
from collections import Counter
from dotenv import load_dotenv

load_dotenv()

CAMINHO_BRONZE = os.getenv("CAMINHO_DRIVE_BRONZE", "./dados_bronze")

RE_ASTRO = re.compile(
    r'<astro-island[^>]*ComplaintReadingClient[^>]*props="([^"]+)"',
    re.DOTALL,
)
RE_TITLE = re.compile(r"<title>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def decodificar_astro(val):
    if isinstance(val, list) and len(val) == 2 and isinstance(val[0], int):
        tipo, dado = val
        if tipo == 0:
            if isinstance(dado, dict):
                return {k: decodificar_astro(v) for k, v in dado.items()}
            return dado
        if tipo == 1 and isinstance(dado, list):
            return [decodificar_astro(x) for x in dado]
        return dado
    if isinstance(val, dict):
        return {k: decodificar_astro(v) for k, v in val.items()}
    return val


def mapear_mais_recentes(pasta_base):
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
            chave = (rel, os.path.getmtime(caminho))
            if hash_url not in arquivos or chave > arquivos[hash_url][0]:
                arquivos[hash_url] = (chave, caminho)
    return {h: d[1] for h, d in arquivos.items()}


def inspecionar():
    arquivos = mapear_mais_recentes(CAMINHO_BRONZE)
    com_astro = 0
    sem_astro = 0
    desativadas = 0
    sem_astro_amostra = []

    problemas = Counter()
    combos = Counter()
    exemplos_por_problema = {}
    exemplo_resolvido = None

    for hash_url, caminho in arquivos.items():
        with gzip.open(caminho, "rt", encoding="utf-8", errors="ignore") as f:
            conteudo = f.read()

        m_title = RE_TITLE.search(conteudo)
        titulo_pag = m_title.group(1).strip().lower() if m_title else ""
        if "reclamação desativada" in titulo_pag or "página não encontrada" in titulo_pag:
            desativadas += 1
            continue

        m = RE_ASTRO.search(conteudo)
        if not m:
            sem_astro += 1
            if len(sem_astro_amostra) < 5:
                sem_astro_amostra.append((os.path.relpath(caminho, CAMINHO_BRONZE), titulo_pag[:70]))
            continue

        com_astro += 1
        bruto = json.loads(html.unescape(m.group(1)))
        dados = decodificar_astro(bruto)
        c = dados.get("complaint", {})

        cat = (c.get("category") or {}).get("name") or ""
        prod = (c.get("productType") or {}).get("name") or ""
        prob = (c.get("problemType") or {}).get("name") or ""

        problemas[prob or "(vazio)"] += 1
        combos[f"{cat} | {prod} | {prob}"] += 1

        if prob and prob not in exemplos_por_problema:
            exemplos_por_problema[prob] = c.get("title", "")[:80]

        if exemplo_resolvido is None and c.get("status") == "SOLVED" and c.get("interactions"):
            interacoes_resumo = []
            for it in c.get("interactions", []):
                interacoes_resumo.append({
                    k: (str(v)[:60] if isinstance(v, str) else v)
                    for k, v in it.items()
                })
            exemplo_resolvido = {
                "status": c.get("status"),
                "created": c.get("created"),
                "evaluated": c.get("evaluated"),
                "solved": c.get("solved"),
                "dealAgain": c.get("dealAgain"),
                "score": c.get("score"),
                "userCity": c.get("userCity"),
                "userState": c.get("userState"),
                "category": cat,
                "productType": prod,
                "problemType": prob,
                "interactions": interacoes_resumo,
            }

    print(f"Total arquivos unicos: {len(arquivos)}")
    print(f"Com JSON Astro: {com_astro} | Desativadas: {desativadas} | Sem JSON Astro: {sem_astro}")
    if sem_astro_amostra:
        print("Amostra sem JSON Astro:", sem_astro_amostra)

    print("\n--- TOP 25 PROBLEMAS NATIVOS (com 1 titulo de exemplo) ---")
    for prob, qtd in problemas.most_common(25):
        ex = exemplos_por_problema.get(prob, "")
        print(f"{qtd:4d} | {prob}  -->  ex: {ex}")

    print("\n--- TOP 15 COMBINACOES (Categoria | Produto | Problema) ---")
    for combo, qtd in combos.most_common(15):
        print(f"{qtd:4d} | {combo}")

    print("\n--- EXEMPLO DE RECLAMACAO RESOLVIDA (campos + interactions) ---")
    print(json.dumps(exemplo_resolvido, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    inspecionar()