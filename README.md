# Scraper Saúde: Reclame AQUI × ANS

Projeto de engenharia e análise de dados que coleta reclamações públicas do Reclame AQUI sobre três operadoras de planos de saúde (**Amil**, **Bradesco Saúde** e **Prevent Senior**), organiza e classifica esses dados e cruza o resultado com indicadores oficiais da **ANS**.

**Pergunta do estudo:** como é a experiência real dos beneficiários dessas três operadoras no pós-atendimento (agilidade, resolução e principais problemas), e quanto essa percepção pública bate com os indicadores oficiais da ANS?

## Aviso legal e LGPD

O projeto tem fins acadêmicos e estatísticos. Os dados coletados são públicos e o próprio portal já oculta os dados sensíveis dos consumidores. A análise olha para o comportamento das empresas, não para pessoas. Os HTMLs brutos e as bases tratadas não vão para o repositório.

## Arquitetura

O projeto segue a arquitetura medalhão:

```text
urls.txt → crawler → fila (SQLite) → scraper → dados_bronze/  (.html.gz)
                        ↑                          │
                        └──────── revisitar.py ────┤
                                                   ↓
                         extrator_silver.py → dados_silver/reclamacoes_silver.csv
                                                   ↓
                notebooks/silver2_classificacao.ipynb → reclamacoes_silver_final.parquet
```

### Bronze: coleta

- `src/crawler.py` percorre as páginas de listagem de cada empresa, pega o link e o status de cada reclamação e faz um UPSERT na fila. Se o link é novo ou o status mudou, a reclamação é marcada com `precisa_baixar = 1`.
- `src/scraper.py` consome a fila em lotes assíncronos e salva o HTML compactado em `dados_bronze/AAAA/MM/DD/{empresa}_{hash_url}.html.gz`.
- O site tem proteção do Cloudflare (Turnstile). Para passar por ela uso `playwright` conectado via CDP a um navegador do `seleniumbase` (`sb_cdp`, com `headless=False`).
- A fila fica em `src/db/controle_fila.db` (SQLite com `aiosqlite` em modo WAL). Todo o SQL fica centralizado em `src/db/db_manager.py`, o que evita o erro `database is locked`.
- Uma reclamação só é marcada como desativada se a página mostrar isso explicitamente. Assim um timeout não vira "link apagado" por engano.

### Revisita

Reclamações antigas saem das primeiras páginas da listagem, e o crawler deixa de ver a mudança de status delas. O `revisitar.py` busca de novo só as que ainda estão em status aberto (`Não Respondida`, `Respondida`, `Em Réplica`), com intervalo mínimo de 24h, e salva uma nova versão datada na Bronze.

### Silver 1: extração

O `src/extrator_silver.py` roda offline em cima da `dados_bronze/`:

- mantém só a versão mais recente de cada reclamação (`hash_url`);
- em vez de usar seletores CSS, lê o JSON que a página carrega dentro da tag `<astro-island>` do componente `ComplaintReadingClient`;
- calcula o tempo até a primeira resposta da empresa (`data_primeira_resposta − data_criacao`).

Resultado: **5.944 reclamações extraídas, sem erros**, salvas em `dados_silver/silver.db` e `dados_silver/reclamacoes_silver.csv`.

Status encontrados: Respondida (2.112), Resolvido (1.425), Não Respondida (848), Em Réplica (652), Não Resolvido (637) e Desativada (270).

### Silver 2: classificação

Feita no notebook `notebooks/silver2_classificacao.ipynb`, no Google Colab (GPU T4), porque o Smart App Control do Windows 11 bloqueou as DLLs do `scipy`/`scikit-learn` localmente.

A classificação usa duas camadas sobre as 5.674 reclamações ativas:

| Camada | Como funciona | Reclamações |
|---|---|---:|
| Tag nativa | As tags de problema do próprio portal (`problema_nativo`) foram agrupadas em categorias de negócio | 4.660 (82,1%) |
| Modelo | "Outro problema", sem tag ou tag rara: ensemble de TF-IDF + LogReg (peso 0,55) com embeddings `intfloat/multilingual-e5-base` + LogReg (peso 0,45) | 1.014 (17,9%) |

Comparação dos modelos (validação cruzada estratificada, 5 folds, nos 4.660 casos com tag):

| Modelo | F1 macro | F1 weighted | Acurácia |
|---|---:|---:|---:|
| TF-IDF + LinearSVC | 0,7476 | 0,7800 | 78,2% |
| TF-IDF + LogReg | 0,7545 | 0,7820 | 78,2% |
| E5 + LogReg | 0,7340 | 0,7570 | 75,4% |
| E5 + LinearSVC | 0,7500 | 0,7765 | 77,6% |
| Ensemble, 8 categorias | 0,7690 | 0,7929 | 79,2% |
| **Ensemble, 7 categorias (final)** | **0,7887** | **0,8044** | **80,4%** |

Na versão final, *Agendamento* e *Rede Credenciada* viraram uma categoria só. As 7 categorias são: Autorização e Cobertura, Agendamento e Rede Credenciada, Atendimento e SAC, Reembolso e Estorno, Financeiro e Cobrança, App/Site e Acesso Digital, e Cancelamento e Contrato.

Também criei duas flags por regex (título + texto):

- `flag_risco_juridico_ans`: menção a ANS, NIP, Procon, liminar, advogado, processo, juizado, Justiça, consumidor.gov, defensoria, Ministério Público ou danos morais.
- `flag_urgencia_clinica`: menção a urgência, emergência, cirurgia, internação, UTI, pronto-socorro, oncologia, câncer, quimio/radioterapia, gestante, parto, recém-nascido, risco de vida, infarto, AVC ou hemorragia. A palavra "idoso" ficou de fora para não enviesar a Prevent Senior.

Colunas novas: `categoria_negocio`, `origem_classificacao`, `confianca_classificacao`, as duas flags, `sla_primeira_resposta_dias`, `faixa_sla` e `ano_mes_criacao`.

### Filtro obrigatório para as análises

O portal transfere parte das reclamações para outras empresas (Odontoprev, hospitais, Bradesco banco/cartões etc.). Toda análise usa só as ativas das três operadoras:

```python
base = df[(df["desativada"] == 0) & (df["empresa"].isin(["amil", "bradesco-saude", "prevent-senior"]))]
```

Isso remove 283 reclamações e deixa **5.391** na base de análise (Amil 2.267, Bradesco Saúde 1.829, Prevent Senior 1.295), abertas entre 06/09/2026 e 28/11/2026.

### Dados da ANS

O arquivo `dados_silver/dim_operadoras_ans.csv` (separador `;`) tem uma linha por operadora. Ele junta:

- o resumo de 6 meses do Reclame AQUI (`companyIndex6Months`), tirado dos próprios HTMLs por `src/aux_scripts/extrair_resumo_operadoras.py`;
- os beneficiários ativos e o IGR (Índice Geral de Reclamações) da ANS, competência 2026-10.

A taxa de resolutividade de NIP e o IDSS ficaram de fora porque os dados publicados são de outros anos, e a ideia era manter tudo em 2026.

## Principais resultados

| | Amil | Bradesco Saúde | Prevent Senior |
|---|---:|---:|---:|
| Beneficiários (ANS) | 6.060.086 | 3.387.859 | 552.248 |
| IGR (ANS) | 93,29 | 97,99 | 73,54 |
| Reclamações RA em 6 meses | 8.137 | 5.428 | 3.598 |
| Reclamações por 100 mil beneficiários | 134,3 | 160,2 | 651,5 |
| Nota RA (6 meses) | 7,4 | 6,9 | 7,8 |
| Mediana até a 1ª resposta¹ | 6,1 dias | 7,0 dias | 1,1 dia |
| Taxa de solução¹ | 67,6% | 62,5% | 74,9% |
| Cita ANS/Justiça¹ | 19,4% | 25,2% | 14,8% |
| Urgência clínica¹ | 30,8% | 33,7% | 42,1% |

¹ Calculado na base de análise (5.391 reclamações). Taxa de solução = resolvidas ÷ avaliadas pelo consumidor.

- **O volume bruto engana.** A Amil tem o maior número de reclamações, mas também é a maior operadora. Por 100 mil beneficiários, a Prevent Senior tem 4,85 vezes mais reclamações que a Amil.
- **A Prevent Senior segura o problema no canal público.** Mesmo com mais reclamações por beneficiário e mais casos de urgência, ela responde mais rápido, resolve mais e tem o menor IGR na ANS.
- **A Bradesco Saúde é o ponto crítico.** É a mais lenta para responder, a que menos resolve, tem a pior nota e o pior IGR, e uma em cada quatro reclamações já cita ANS, Procon ou Justiça.

**Limitações:** a janela é de cerca de 3 meses; o Reclame AQUI só mostra quem decidiu reclamar em público; as flags indicam menção, não processo de fato; e 368 das 955 reclamações classificadas pelo modelo na base de análise têm confiança abaixo de 0,50.

## Estrutura

```text
Scraper-Saude/
├── main.py                 # rotina diária: crawler → scraper → e-mail
├── revisitar.py            # revisita reclamações em status aberto
├── requirements.txt
├── .env.example
├── urls.txt                # URLs das listagens (não versionado)
├── src/
│   ├── crawler.py
│   ├── scraper.py
│   ├── extrator_silver.py
│   ├── db/
│   │   ├── db_creator.py
│   │   └── db_manager.py
│   └── aux_scripts/
│       ├── extrair_resumo_operadoras.py
│       ├── sincronizar_status_bronze.py
│       ├── inspecionar_bronze.py
│       ├── gerador_relatorio.py
│       └── testar_banco.py
├── notebooks/
│   └── silver2_classificacao.ipynb
├── dados_bronze/           # não versionado
└── dados_silver/           # não versionado
```

Tabela da fila (`fila_reclamacoes`): `hash_url` (chave), `empresa`, `url_completa`, `status_reclamacao`, `precisa_baixar` e `data_ultima_verificacao`.

## Como rodar

```bash
python -m venv .venv
.venv\Scripts\activate          
pip install -r requirements.txt
playwright install chromium
copy .env.example .env         
```

| Etapa | Comando |
|---|---|
| Coleta diária | `python main.py` |
| Revisita | `python revisitar.py` |
| Silver 1 | `python src/extrator_silver.py` |
| Silver 2 | rodar o notebook no Colab com o `reclamacoes_silver.csv` e copiar as saídas para `dados_silver/` |
| Resumo das operadoras | `python src/aux_scripts/extrair_resumo_operadoras.py` |

## Desafios

1. **Cloudflare:** troquei o Playwright puro pelo SeleniumBase (`sb_cdp`) com Playwright via CDP.
2. **`database is locked`:** conexão centralizada no `db_manager.py` e SQLite em modo WAL.
3. **Links "zumbis":** a reclamação só é marcada como desativada quando a página diz isso.
4. **Status congelado:** criei o fluxo de revisita.
5. **HTML instável:** leitura do JSON da página em vez de seletores CSS.
6. **DLLs bloqueadas no Windows:** a Silver 2 foi para o Colab.
7. **Reclamações transferidas:** filtro obrigatório das três operadoras.

## Próximos passos

- Retreinar o modelo.
- Aumentar a janela de tempo e o número de operadoras.
- Cruzar com as NIPs por operadora quando a ANS publicar dados mais recentes.

## Referências

- [Playwright para Python](https://playwright.dev/python/docs/api/class-playwright)
- [SeleniumBase](https://seleniumbase.io/)
- [intfloat/multilingual-e5-base](https://huggingface.co/intfloat/multilingual-e5-base)
- [ANS: beneficiários ativos e Índice Geral de Reclamações por operadora](https://www.gov.br/ans/pt-br/assuntos/informacoes-e-avaliacoes-de-operadoras/indice-de-reclamacoes-2)
