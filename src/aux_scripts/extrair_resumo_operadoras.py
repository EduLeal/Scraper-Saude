import csv
import gzip
import html
import json
import os
import re
from dotenv import load_dotenv

load_dotenv()

CAMINHO_BRONZE = os.getenv("CAMINHO_DRIVE_BRONZE", "./dados_bronze")
PASTA_SILVER = os.getenv("CAMINHO_SILVER", "./dados_silver")
CAMINHO_SAIDA = os.path.join(PASTA_SILVER, "dim_operadoras_ans.csv")

ALVOS = {"amil", "bradesco-saude", "prevent-senior"}

RE_ASTRO = re.compile(
    r'<astro-island[^>]*ComplaintReadingClient[^>]*props="([^"]+)"',
    re.DOTALL,
)
RE_PARES = re.compile(r"([a-zA-Z0-9_]+)=([^,}]+)")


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


def parse_index_6m(texto):
    if not texto:
        return {}
    return {k.strip(): v.strip() for k, v in RE_PARES.findall(str(texto))}


def listar_arquivos_recentes_primeiro(pasta_base):
    lista = []
    for raiz, _, nomes in os.walk(pasta_base):
        for nome in nomes:
            if not nome.endswith(".html.gz"):
                continue
            sem_ext = nome.removesuffix(".html.gz")
            if "_" not in sem_ext:
                continue
            empresa_arq = sem_ext.split("_", 1)[0]
            if empresa_arq not in ALVOS:
                continue
            caminho = os.path.join(raiz, nome)
            rel = os.path.relpath(caminho, pasta_base).replace("\\", "/")
            lista.append((rel, os.path.getmtime(caminho), empresa_arq, caminho))
    lista.sort(reverse=True)
    return lista


def extrair():
    arquivos = listar_arquivos_recentes_primeiro(CAMINHO_BRONZE)
    encontrados = {}

    for _, _, empresa_arq, caminho in arquivos:
        if len(encontrados) == len(ALVOS):
            break
        if empresa_arq in encontrados:
            continue

        try:
            with gzip.open(caminho, "rt", encoding="utf-8", errors="ignore") as f:
                conteudo = f.read()
        except Exception:
            continue

        m = RE_ASTRO.search(conteudo)
        if not m:
            continue

        dados = decodificar_astro(json.loads(html.unescape(m.group(1))))
        comp = dados.get("company") or {}
        slug = comp.get("shortname")
        if slug not in ALVOS or slug in encontrados:
            continue

        idx = parse_index_6m(comp.get("companyIndex6Months"))
        if not idx:
            continue

        sla_seg = float(idx.get("averageAnswerTime", 0) or 0)

        encontrados[slug] = {
            "empresa": slug,
            "empresa_nome": comp.get("companyName"),
            "registro_ans": "",
            "ans_beneficiarios_ativos": "",
            "ans_idss": "",
            "ans_igr": "",
            "ans_resolutividade_nip_pct": "",
            "ans_competencia": "",
            "ra_inicio_6m": idx.get("start", "")[:10],
            "ra_fim_6m": idx.get("end", "")[:10],
            "ra_reputacao_6m": idx.get("status", ""),
            "ra_nota_6m": float(idx.get("finalScore", 0) or 0),
            "ra_nota_consumidor_6m": float(idx.get("consumerScore", 0) or 0),
            "ra_total_reclamacoes_6m": int(float(idx.get("totalComplains", 0) or 0)),
            "ra_total_avaliadas_6m": int(float(idx.get("totalEvaluated", 0) or 0)),
            "ra_pct_respondidas_6m": float(idx.get("answeredPercentual", 0) or 0),
            "ra_pct_solucao_6m": float(idx.get("solvedPercentual", 0) or 0),
            "ra_pct_voltaria_6m": float(idx.get("dealAgainPercentual", 0) or 0),
            "ra_sla_medio_dias_6m": round(sla_seg / 86400.0, 2) if sla_seg else None,
        }

    linhas = [encontrados[k] for k in sorted(encontrados.keys())]
    os.makedirs(PASTA_SILVER, exist_ok=True)

    colunas = list(linhas[0].keys()) if linhas else []
    with open(CAMINHO_SAIDA, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=colunas)
        writer.writeheader()
        writer.writerows(linhas)

    print(f"Salvo em: {CAMINHO_SAIDA}\n")
    for l in linhas:
        print(
            f"{l['empresa']:15s} | nota={l['ra_nota_6m']} ({l['ra_reputacao_6m']}) | "
            f"recl_6m={l['ra_total_reclamacoes_6m']} | solucao={l['ra_pct_solucao_6m']}% | "
            f"sla_medio={l['ra_sla_medio_dias_6m']}d | janela={l['ra_inicio_6m']} a {l['ra_fim_6m']}"
        )


if __name__ == "__main__":
    extrair()