import csv
import gzip
import html
import json
import os
import re
import sqlite3
from collections import Counter
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

CAMINHO_BRONZE = os.getenv("CAMINHO_DRIVE_BRONZE", "./dados_bronze")
PASTA_SILVER = os.getenv("CAMINHO_SILVER", "./dados_silver")
CAMINHO_DB_SILVER = os.path.join(PASTA_SILVER, "silver.db")
CAMINHO_CSV_SILVER = os.path.join(PASTA_SILVER, "reclamacoes_silver.csv")

MAPA_STATUS = {
    "PENDING": "Não Respondida",
    "ANSWERED": "Respondida",
    "REPLY": "Em Réplica",
    "SOLVED": "Resolvido",
    "NOT_SOLVED": "Não Resolvido",
}

#ia deu uma bela ajuda com esses regex, mas ainda assim tive que ajustar algumas coisas
RE_ASTRO = re.compile(
    r'<astro-island[^>]*ComplaintReadingClient[^>]*props="([^"]+)"',
    re.DOTALL,
)
RE_TITLE = re.compile(r"<title>(.*?)</title>", re.IGNORECASE | re.DOTALL)
RE_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
RE_TAGS = re.compile(r"<[^>]+>")
RE_DATA_PASTA = re.compile(r"(\d{4})/(\d{2})/(\d{2})")

COLUNAS = [
    "hash_url",
    "legacy_id",
    "empresa",
    "empresa_nome",
    "status",
    "desativada",
    "titulo",
    "texto_reclamacao",
    "data_criacao",
    "data_coleta",
    "cidade",
    "uf",
    "categoria_nativa",
    "produto_nativo",
    "problema_nativo",
    "qtd_interacoes",
    "teve_resposta",
    "data_primeira_resposta",
    "sla_primeira_resposta_horas",
    "texto_primeira_resposta",
    "teve_replica",
    "avaliada",
    "resolvido",
    "voltaria_negocio",
    "nota",
    "consideracao_final",
    "data_avaliacao",
]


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


def limpar_texto(texto):
    if not texto:
        return ""
    texto = RE_BR.sub("\n", str(texto))
    texto = RE_TAGS.sub(" ", texto)
    texto = html.unescape(texto)
    linhas = [re.sub(r"[ \t]+", " ", l).strip() for l in texto.splitlines()]
    return "\n".join(l for l in linhas if l)


def parse_data(valor):
    if not valor:
        return None
    s = str(valor).strip().replace("Z", "")
    if "." in s:
        s = s.split(".", 1)[0]
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def mapear_mais_recentes(pasta_base):
    arquivos = {}
    for raiz, _, nomes in os.walk(pasta_base):
        for nome in nomes:
            if not nome.endswith(".html.gz"):
                continue
            sem_ext = nome.removesuffix(".html.gz")
            if "_" not in sem_ext:
                continue
            empresa, hash_url = sem_ext.split("_", 1)
            caminho = os.path.join(raiz, nome)
            rel = os.path.relpath(caminho, pasta_base).replace("\\", "/")
            chave = (rel, os.path.getmtime(caminho))
            if hash_url not in arquivos or chave > arquivos[hash_url][0]:
                arquivos[hash_url] = (chave, empresa, caminho, rel)
    return arquivos


def extrair_data_coleta(caminho_rel):
    m = RE_DATA_PASTA.search(caminho_rel)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return None


def extrair_registro(hash_url, empresa_arquivo, caminho, caminho_rel, tipos_interacao):
    with gzip.open(caminho, "rt", encoding="utf-8", errors="ignore") as f:
        conteudo = f.read()

    data_coleta = extrair_data_coleta(caminho_rel)
    m_title = RE_TITLE.search(conteudo)
    titulo_pag = m_title.group(1).strip().lower() if m_title else ""

    if "reclamação desativada" in titulo_pag or "página não encontrada" in titulo_pag:
        reg = {col: None for col in COLUNAS}
        reg["hash_url"] = hash_url
        reg["empresa"] = empresa_arquivo
        reg["status"] = "Desativada"
        reg["desativada"] = 1
        reg["data_coleta"] = data_coleta
        return reg

    m = RE_ASTRO.search(conteudo)
    if not m:
        return None

    dados = decodificar_astro(json.loads(html.unescape(m.group(1))))
    c = dados.get("complaint") or {}

    status_raw = c.get("status")
    status = MAPA_STATUS.get(status_raw, status_raw)

    dt_criacao = parse_data(c.get("created"))
    data_criacao = dt_criacao.strftime("%Y-%m-%d %H:%M:%S") if dt_criacao else None

    interacoes = c.get("interactions") or []
    interacoes_ordenadas = sorted(interacoes, key=lambda x: str(x.get("created") or ""))

    primeira_resp = None
    final_answer = None
    teve_replica = 0

    for it in interacoes_ordenadas:
        tipo = str(it.get("type") or "")
        tipos_interacao[tipo] += 1

        if tipo == "ANSWER" and primeira_resp is None:
            primeira_resp = it
        elif tipo == "FINAL_ANSWER":
            final_answer = it
        elif "REPLY" in tipo.upper():
            teve_replica = 1

    teve_resposta = 1 if primeira_resp else 0
    dt_resp = parse_data(primeira_resp.get("created")) if primeira_resp else None
    data_primeira_resp = dt_resp.strftime("%Y-%m-%d %H:%M:%S") if dt_resp else None
    texto_primeira_resp = limpar_texto(primeira_resp.get("message")) if primeira_resp else None

    sla_horas = None
    if dt_criacao and dt_resp:
        diff_horas = (dt_resp - dt_criacao).total_seconds() / 3600.0
        if diff_horas >= 0:
            sla_horas = round(diff_horas, 2)

    avaliada = 1 if c.get("evaluated") else 0
    resolvido = (1 if c.get("solved") else 0) if avaliada else None
    voltaria = (1 if c.get("dealAgain") else 0) if avaliada else None

    nota = None
    score_raw = c.get("score")
    if avaliada and score_raw not in (None, ""):
        try:
            nota = float(str(score_raw).replace(",", "."))
        except ValueError:
            nota = None

    consideracao_final = limpar_texto(final_answer.get("message")) if final_answer else None
    dt_aval = parse_data(final_answer.get("created")) if final_answer else None
    data_avaliacao = dt_aval.strftime("%Y-%m-%d %H:%M:%S") if dt_aval else None

    return {
        "hash_url": hash_url,
        "legacy_id": str(c.get("legacyId")) if c.get("legacyId") is not None else None,
        "empresa": c.get("companyShortname") or empresa_arquivo,
        "empresa_nome": c.get("companyName"),
        "status": status,
        "desativada": 1 if c.get("disabled") else 0,
        "titulo": limpar_texto(c.get("title")),
        "texto_reclamacao": limpar_texto(c.get("description")),
        "data_criacao": data_criacao,
        "data_coleta": data_coleta,
        "cidade": (c.get("userCity") or "").strip() or None,
        "uf": (c.get("userState") or "").strip() or None,
        "categoria_nativa": ((c.get("category") or {}).get("name") or "").strip() or None,
        "produto_nativo": ((c.get("productType") or {}).get("name") or "").strip() or None,
        "problema_nativo": ((c.get("problemType") or {}).get("name") or "").strip() or None,
        "qtd_interacoes": len(interacoes),
        "teve_resposta": teve_resposta,
        "data_primeira_resposta": data_primeira_resp,
        "sla_primeira_resposta_horas": sla_horas,
        "texto_primeira_resposta": texto_primeira_resp,
        "teve_replica": teve_replica,
        "avaliada": avaliada,
        "resolvido": resolvido,
        "voltaria_negocio": voltaria,
        "nota": nota,
        "consideracao_final": consideracao_final,
        "data_avaliacao": data_avaliacao,
    }


def salvar_sqlite(registros):
    os.makedirs(PASTA_SILVER, exist_ok=True)
    con = sqlite3.connect(CAMINHO_DB_SILVER)
    cur = con.cursor()

    cur.execute("DROP TABLE IF EXISTS reclamacoes_silver")
    cur.execute('''
        CREATE TABLE reclamacoes_silver (
            hash_url TEXT PRIMARY KEY,
            legacy_id TEXT,
            empresa TEXT,
            empresa_nome TEXT,
            status TEXT,
            desativada INTEGER,
            titulo TEXT,
            texto_reclamacao TEXT,
            data_criacao TEXT,
            data_coleta TEXT,
            cidade TEXT,
            uf TEXT,
            categoria_nativa TEXT,
            produto_nativo TEXT,
            problema_nativo TEXT,
            qtd_interacoes INTEGER,
            teve_resposta INTEGER,
            data_primeira_resposta TEXT,
            sla_primeira_resposta_horas REAL,
            texto_primeira_resposta TEXT,
            teve_replica INTEGER,
            avaliada INTEGER,
            resolvido INTEGER,
            voltaria_negocio INTEGER,
            nota REAL,
            consideracao_final TEXT,
            data_avaliacao TEXT
        )
    ''')

    placeholders = ",".join("?" for _ in COLUNAS)
    linhas = [tuple(r[col] for col in COLUNAS) for r in registros]
    cur.executemany(
        f"INSERT INTO reclamacoes_silver ({','.join(COLUNAS)}) VALUES ({placeholders})",
        linhas,
    )
    con.commit()
    con.close()


def salvar_csv(registros):
    os.makedirs(PASTA_SILVER, exist_ok=True)
    with open(CAMINHO_CSV_SILVER, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=COLUNAS)
        writer.writeheader()
        writer.writerows(registros)


def executar():
    arquivos = mapear_mais_recentes(CAMINHO_BRONZE)
    print(f"Arquivos unicos na bronze: {len(arquivos)}")

    registros = []
    erros = 0
    tipos_interacao = Counter()
    problemas = Counter()
    status_cnt = Counter()

    for hash_url, (_, empresa, caminho, rel) in arquivos.items():
        try:
            reg = extrair_registro(hash_url, empresa, caminho, rel, tipos_interacao)
            if reg:
                registros.append(reg)
                status_cnt[reg["status"]] += 1
                if not reg["desativada"]:
                    problemas[reg["problema_nativo"] or "(vazio)"] += 1
            else:
                erros += 1
        except Exception as e:
            print(f"Erro em {hash_url}: {e}")
            erros += 1

    salvar_sqlite(registros)
    salvar_csv(registros)

    print(f"\nExtraidos: {len(registros)} | Erros: {erros}")
    print(f"Salvo em: {CAMINHO_DB_SILVER} e {CAMINHO_CSV_SILVER}")
    print("\nStatus:", dict(status_cnt))
    print("Tipos de interacao encontrados:", dict(tipos_interacao))
    print(f"Total de problemas nativos distintos: {len(problemas)}")
    print("\nProblemas nativos com >= 15 ocorrencias:")
    for prob, qtd in problemas.most_common():
        if qtd < 15:
            break
        print(f"  {qtd:4d} | {prob}")


if __name__ == "__main__":
    executar()