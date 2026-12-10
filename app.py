import os
import json
import time
import base64
import traceback
import unicodedata
from datetime import datetime
from typing import Optional, Dict, Any
from pathlib import Path
import streamlit as st
import streamlit.components.v1 as components
import psycopg
from psycopg.rows import dict_row
import shutil
import tempfile



# =========================================================================
# CONFIGURAÇÃO DA PÁGINA STREAMLIT (TELA CHEIA SEM BORDAS)
# =========================================================================
st.set_page_config(
    page_title="Painel Executivo de Gestão & SAC",
    page_icon="☕",
    layout="wide",
    initial_sidebar_state="collapsed"
)

st.markdown("""
    <style>
        #MainMenu, header, footer, [data-testid="stToolbar"], [data-testid="stDecoration"] {
            display: none !important;
        }
        .block-container {
            padding: 0 !important;
            max-width: 100% !important;
            margin: 0 !important;
        }
        iframe:not([height="0"]) {
            border: none !important;
            width: 100% !important;
            min-height: 100vh !important;
            display: block !important;
        }
        iframe[height="0"] {
            display: none !important;
            height: 0 !important;
            min-height: 0 !important;
        }
    </style>
""", unsafe_allow_html=True)

BASE_DIR = Path(__file__).resolve().parent

DEFAULT_DB_URL = "postgresql://postgres.asptoykwjnpxwvnixslw:[SUA-SENHA]@aws-0-sa-east-1.pooler.supabase.com:5432/postgres"

# Prioriza st.secrets (Streamlit Cloud), depois variável de ambiente, depois DEFAULT_DB_URL
try:
    DATABASE_URL = st.secrets.get("DATABASE_URL", os.getenv("DATABASE_URL", DEFAULT_DB_URL))
except Exception:
    DATABASE_URL = os.getenv("DATABASE_URL", DEFAULT_DB_URL)

# 1. Localiza o index.html em frontend/, templates/ ou na raiz
ARQUIVO_HTML_ORIGEM = None
for caminho_teste in [
    BASE_DIR / "frontend" / "index.html",
    BASE_DIR / "templates" / "index.html",
    BASE_DIR / "index.html",
]:
    if caminho_teste.is_file():
        ARQUIVO_HTML_ORIGEM = caminho_teste
        break

if ARQUIVO_HTML_ORIGEM is None:
    st.error("Erro crítico: index.html não encontrado no repositório.")
    st.stop()

# 2. Carrega o logotipo em Base64 de static/img/Logotipo.png
def obter_logo_base64() -> str:
    caminhos_possiveis = [
        BASE_DIR / "static" / "img" / "Logotipo.png",
        Path.cwd() / "static" / "img" / "Logotipo.png",
        BASE_DIR / "static" / "img" / "logotipo.png",
        BASE_DIR / "Logotipo.png",
    ]
    for caminho in caminhos_possiveis:
        if caminho.is_file():
            with open(caminho, "rb") as f:
                b64 = base64.b64encode(f.read()).decode("utf-8")
                return f"data:image/png;base64,{b64}"
    return ""

LOGO_DATA_URI = obter_logo_base64()

# 3. Cria pasta isolada com o index.html e injeta o logotipo diretamente nas tags <img>
BUILD_COMPONENT_DIR = Path(tempfile.gettempdir()) / "mastercafe_sac_component"
BUILD_COMPONENT_DIR.mkdir(parents=True, exist_ok=True)
DESTINO_HTML = BUILD_COMPONENT_DIR / "index.html"

html_conteudo = ARQUIVO_HTML_ORIGEM.read_text(encoding="utf-8")
if LOGO_DATA_URI:
    html_conteudo = html_conteudo.replace('id="loginLogoImg"', f'id="loginLogoImg" src="{LOGO_DATA_URI}"')
    html_conteudo = html_conteudo.replace('id="headerLogoImg"', f'id="headerLogoImg" src="{LOGO_DATA_URI}"')

DESTINO_HTML.write_text(html_conteudo, encoding="utf-8")

# 4. Declara o componente bidirecional apontando para a pasta compilada (apenas uma vez)
sac_component = components.declare_component("painel_sac_app", path=str(BUILD_COMPONENT_DIR))


# =========================================================================
# INÍCIO: get_db_connection
# =========================================================================
def get_db_connection(autocommit: bool = False):
    conn = psycopg.connect(
        DATABASE_URL,
        row_factory=dict_row,
        connect_timeout=15,
        autocommit=autocommit
    )
    conn.execute("SET client_encoding TO 'UTF8'")
    return conn
# =========================================================================
# TÉRMINO: get_db_connection
# =========================================================================


# =========================================================================
# INÍCIO: normalizar_utf8_seguro
# =========================================================================
def normalizar_utf8_seguro(valor: Any) -> str:
    """Repara dupla codificação UTF-8/Latin-1/CP1252, sequências ï¿½ e restaura tokens PT-BR."""
    if valor is None:
        return ""
    if isinstance(valor, (bytes, bytearray)):
        try:
            texto = valor.decode("utf-8")
        except UnicodeDecodeError:
            texto = valor.decode("cp1252", errors="replace")
    else:
        texto = str(valor)

    if not texto:
        return ""

    # 1. Repara dupla ou tripla codificação (Latin-1/CP1252 -> UTF-8)
    for _ in range(3):
        if any(marcador in texto for marcador in ("\u00c3", "\u00c2", "\u00e2\u20ac", "\u00c5")):
            reparado = None
            for enc in ("cp1252", "latin-1"):
                try:
                    tentativa = texto.encode(enc).decode("utf-8")
                    if tentativa and tentativa != texto:
                        reparado = tentativa
                        break
                except Exception:
                    continue
            if reparado:
                texto = reparado
            else:
                break
        else:
            break

    # 2. Converte sequências literais de erro de encoding para \ufffd
    U = "\ufffd"
    for seq_corrompida in ("\u00ef\u00bf\u00bd", "ï¿½", "?"):
        if seq_corrompida == "?" and "?" in texto:
            import re
            texto = re.sub(r"(?<=[A-Za-zÀ-ÿ])\?(?=[A-Za-zÀ-ÿ])", U, texto)
        elif seq_corrompida in texto:
            texto = texto.replace(seq_corrompida, U)

    # 3. Restaura palavras e sufixos PT-BR quando existir \ufffd
    if U in texto:
        substituicoes_fffd = [
            (f"{U}{U}o", "ção"), (f"{U}{U}O", "ÇÃO"),
            (f"{U}{U}es", "ções"), (f"{U}{U}ES", "ÇÕES"),
            (f"{U}{U}a", "ça"), (f"{U}{U}A", "ÇA"),
            (f"{U}{U}as", "ças"), (f"{U}{U}AS", "ÇAS"),
            (f"Ind{U}stria", "Indústria"), (f"IND{U}STRIA", "INDÚSTRIA"),
            (f"Ind{U}strias", "Indústrias"), (f"IND{U}STRIAS", "INDÚSTRIAS"),
            (f"Com{U}rcio", "Comércio"), (f"COM{U}RCIO", "COMÉRCIO"),
            (f"Servi{U}os", "Serviços"), (f"SERVI{U}OS", "SERVIÇOS"),
            (f"Servi{U}o", "Serviço"), (f"SERVI{U}O", "SERVIÇO"),
            (f"Solu{U}{U}es", "Soluções"), (f"SOLU{U}{U}ES", "SOLUÇÕES"),
            (f"Solu{U}{U}o", "Solução"), (f"SOLU{U}{U}O", "SOLUÇÃO"),
            (f"Condom{U}nio", "Condomínio"), (f"CONDOM{U}NIO", "CONDOMÍNIO"),
            (f"Cl{U}nica", "Clínica"), (f"CL{U}NICA", "CLÍNICA"),
            (f"Sa{U}de", "Saúde"), (f"SA{U}DE", "SAÚDE"),
            (f"Educa{U}{U}o", "Educação"), (f"EDUCA{U}{U}O", "EDUCAÇÃO"),
            (f"Funda{U}{U}o", "Fundação"), (f"FUNDA{U}{U}O", "FUNDAÇÃO"),
            (f"Associa{U}{U}o", "Associação"), (f"ASSOCIA{U}{U}O", "ASSOCIAÇÃO"),
            (f"Coopera{U}{U}o", "Cooperação"), (f"Cooperativa", "Cooperativa"),
            (f"Agropecu{U}ria", "Agropecuária"), (f"AGROPECU{U}RIA", "AGROPECUÁRIA"),
            (f"Metal{U}rgica", "Metalúrgica"), (f"METAL{U}RGICA", "METALÚRGICA"),
            (f"Sider{U}rgica", "Siderúrgica"), (f"SIDER{U}RGICA", "SIDERÚRGICA"),
            (f"Qu{U}mica", "Química"), (f"QU{U}MICA", "QUÍMICA"),
            (f"Farmac{U}utica", "Farmacêutica"), (f"FARMAC{U}UTICA", "FARMACÊUTICA"),
            (f"Pl{U}sticos", "Plásticos"), (f"PL{U}STICOS", "PLÁSTICOS"),
            (f"Pl{U}stico", "Plástico"), (f"PL{U}STICO", "PLÁSTICO"),
            (f"El{U}trica", "Elétrica"), (f"EL{U}TRICA", "ELÉTRICA"),
            (f"Eletr{U}nica", "Eletrônica"), (f"ELETR{U}NICA", "ELETRÔNICA"),
            (f"Mec{U}nica", "Mecânica"), (f"MEC{U}NICA", "MECÂNICA"),
            (f"Cer{U}mica", "Cerâmica"), (f"CER{U}MICA", "CERÂMICA"),
            (f"Gr{U}fica", "Gráfica"), (f"GR{U}FICA", "GRÁFICA"),
            (f"T{U}xtil", "Têxtil"), (f"T{U}XTIL", "TÊXTIL"),
            (f"Log{U}stica", "Logística"), (f"LOG{U}STICA", "LOGÍSTICA"),
            (f"Engenharia", "Engenharia"),
            (f"Constru{U}{U}o", "Construção"), (f"CONSTRU{U}{U}O", "CONSTRUÇÃO"),
            (f"Incorpora{U}{U}o", "Incorporação"), (f"INCORPORA{U}{U}O", "INCORPORAÇÃO"),
            (f"Previden{U}a", "Previdência"), (f"Previd{U}ncia", "Previdência"),
            (f"Assist{U}ncia", "Assistência"), (f"ASSIST{U}NCIA", "ASSISTÊNCIA"),
            (f"Emerg{U}ncia", "Emergência"), (f"EMERG{U}NCIA", "EMERGÊNCIA"),
            (f"M{U}dica", "Médica"), (f"M{U}dico", "Médico"),
            (f"Odontol{U}gica", "Odontológica"), (f"Laborat{U}rio", "Laboratório"),
            (f"LABORAT{U}RIO", "LABORATÓRIO"),
            (f"Universit{U}rio", "Universitário"), (f"Universit{U}ria", "Universitária"),
            (f"Col{U}gio", "Colégio"), (f"COL{U}GIO", "COLÉGIO"),
            (f"Ag{U}ncia", "Agência"), (f"AG{U}NCIA", "AGÊNCIA"),
            (f"Cart{U}rio", "Cartório"), (f"CART{U}RIO", "CARTÓRIO"),
            (f"Administra{U}{U}o", "Administração"), (f"ADMINISTRA{U}{U}O", "ADMINISTRAÇÃO"),
            (f"Produ{U}{U}o", "Produção"), (f"PRODU{U}{U}O", "PRODUÇÃO"),
            (f"Expedi{U}{U}o", "Expedição"), (f"EXPEDI{U}{U}O", "EXPEDIÇÃO"),
            (f"Manuten{U}{U}o", "Manutenção"), (f"MANUTEN{U}{U}O", "MANUTENÇÃO"),
            (f"Refeit{U}rio", "Refeitório"), (f"REFEIT{U}RIO", "REFEITÓRIO"),
            (f"Recep{U}{U}o", "Recepção"), (f"RECEP{U}{U}O", "RECEPÇÃO"),
            (f"Portaria", "Portaria"),
            (f"F{U}brica", "Fábrica"), (f"F{U}BRICA", "FÁBRICA"),
            (f"Galp{U}o", "Galpão"), (f"GALP{U}O", "GALPÃO"),
            (f"Sal{U}o", "Salão"), (f"SAL{U}O", "SALÃO"),
            (f"Audit{U}rio", "Auditório"), (f"AUDIT{U}RIO", "AUDITÓRIO"),
            (f"Escrit{U}rio", "Escritório"), (f"ESCRIT{U}RIO", "ESCRITÓRIO"),
            (f"Consult{U}rio", "Consultório"), (f"CONSULT{U}RIO", "CONSULTÓRIO"),
            (f"Ambulat{U}rio", "Ambulatório"), (f"AMBULAT{U}RIO", "AMBULATÓRIO"),
            (f"Vesti{U}rio", "Vestiário"), (f"VESTI{U}RIO", "VESTIÁRIO"),
            (f"Sanit{U}rio", "Sanitário"), (f"SANIT{U}RIO", "SANITÁRIO"),
            (f"Estacionamento", "Estacionamento"),
            (f"Esta{U}{U}o", "Estação"), (f"ESTA{U}{U}O", "ESTAÇÃO"),
            (f"P{U}tio", "Pátio"), (f"P{U}TIO", "PÁTIO"),
            (f"Pr{U}dio", "Prédio"), (f"PR{U}DIO", "PRÉDIO"),
            (f"T{U}rreo", "Térreo"), (f"T{U}RREO", "TÉRREO"),
            (f"Subsolo", "Subsolo"),
            (f"Dep{U}sito", "Depósito"), (f"DEP{U}SITO", "DEPÓSITO"),
            (f"Armaz{U}m", "Armazém"), (f"ARMAZ{U}M", "ARMAZÉM"),
            (f"Diretoria", "Diretoria"),
            (f"Ger{U}ncia", "Gerência"), (f"GER{U}NCIA", "GERÊNCIA"),
            (f"Supervis{U}o", "Supervisão"), (f"SUPERVIS{U}O", "SUPERVISÃO"),
            (f"Coordena{U}{U}o", "Coordenação"), (f"COORDENA{U}{U}O", "COORDENAÇÃO"),
            (f"Opera{U}{U}o", "Operação"), (f"OPERA{U}{U}O", "OPERAÇÃO"),
            (f"Opera{U}{U}es", "Operações"), (f"OPERA{U}{U}ES", "OPERAÇÕES"),
            (f"Inspe{U}{U}o", "Inspeção"), (f"INSPE{U}{U}O", "INSPEÇÃO"),
            (f"Qualidade", "Qualidade"),
            (f"Seguran{U}a", "Segurança"), (f"SEGURAN{U}A", "SEGURANÇA"),
            (f"Inform{U}tica", "Informática"), (f"INFORM{U}TICA", "INFORMÁTICA"),
            (f"Tecnologia", "Tecnologia"),
            (f"Treinamento", "Treinamento"),
            (f"Conviv{U}ncia", "Convivência"), (f"CONVIV{U}NCIA", "CONVIVÊNCIA"),
            (f"{U}rea", "Área"), (f"{U}REA", "ÁREA"),
            (f"Cafeteria", "Cafeteria"),
            (f"Lanchonete", "Lanchonete"),
            (f"Cozinha", "Cozinha"),
            (f"Copa", "Copa"),
            (f"S{U}o ", "São "), (f"S{U}O ", "SÃO "),
            (f"Ribeir{U}o", "Ribeirão"), (f"RIBEIR{U}O", "RIBEIRÃO"),
            (f"Ja{U}", "Jaú"), (f"JA{U}", "JAÚ"),
            (f"Goi{U}nia", "Goiânia"), (f"Bras{U}lia", "Brasília"),
            (f"Cuiab{U}", "Cuiabá"), (f"Bel{U}m", "Belém"),
            (f"Macei{U}", "Maceió"), (f"Florian{U}polis", "Florianópolis"),
            (f"Mat{U}o", "Matão"), (f"MAT{U}O", "MATÃO"),
            (f"Taquaritinga", "Taquaritinga"),
            (f"Am{U}rico", "Américo"), (f"AM{U}RICO", "AMÉRICO"),
            (f"Ibitinga", "Ibitinga"),
            (f"Bebedouro", "Bebedouro"),
            (f"Sert{U}ozinho", "Sertãozinho"), (f"SERT{U}OZINHO", "SERTÃOZINHO"),
            (f"Jaboticabal", "Jaboticabal"),
            (f"N{U}o", "Não"), (f"N{U}O", "NÃO"),
            (f"Caf{U}", "Café"), (f"CAF{U}", "CAFÉ"),
            (f"Cr{U}dito", "Crédito"), (f"D{U}bito", "Débito"),
            (f"Devolu{U}{U}o", "Devolução"), (f"Transa{U}{U}o", "Transação"),
            (f"Observa{U}{U}o", "Observação"), (f"Descri{U}{U}o", "Descrição"),
            (f"M{U}quina", "Máquina"), (f"M{U}quinas", "Máquinas"),
            (f"M{U}dio", "Médio"), (f"M{U}dia", "Média"),
            (f"Cart{U}o", "Cartão"), (f"cart{U}o", "cartão"),
            (f"Aleat{U}ria", "Aleatória"), (f"N{U}mero", "Número"),
            (f"Hor{U}rio", "Horário"), (f"Relat{U}rio", "Relatório"),
            (f"Usu{U}rio", "Usuário"), (f"Funcion{U}rio", "Funcionário"),
            (f"{U}gua", "Água"), (f"A{U}{U}car", "Açúcar"),
            (f"Ch{U}", "Chá"), (f"P{U}o", "Pão"),
            (f"Eug{U}nio", "Eugênio"), (f"EUG{U}NIO", "EUGÊNIO"),
            (f"Jo{U}o", "João"), (f"Jos{U}", "José"),
            (f"Ant{U}nio", "Antônio"), (f"S{U}rgio", "Sérgio"),
            (f"M{U}rcio", "Márcio"), (f"M{U}rcia", "Márcia"),
            (f"Andr{U}", "André"), (f"L{U}cia", "Lúcia"),
            (f"Patr{U}cia", "Patrícia"), (f"Cl{U}udia", "Cláudia"),
            (f"Fl{U}via", "Flávia"), (f"Vit{U}ria", "Vitória"),
            (f"Val{U}ria", "Valéria"), (f"Rog{U}rio", "Rogério"),
            (f"C{U}sar", "César"), (f"V{U}tor", "Vítor"),
            (f"N{U}", "Nº"), (f"n{U}", "nº"),
        ]
        for errado, certo in substituicoes_fffd:
            if errado in texto:
                texto = texto.replace(errado, certo)

        texto = texto.replace(f"{U}o ", "ão ").replace(f"{U}O ", "ÃO ")
        texto = texto.replace(f"{U}es ", "ões ").replace(f"{U}ES ", "ÕES ")
        if texto.endswith(f"{U}o"):
            texto = texto[:-2] + "ão"
        elif texto.endswith(f"{U}O"):
            texto = texto[:-2] + "ÃO"
        if texto.endswith(f"{U}es"):
            texto = texto[:-3] + "ões"
        elif texto.endswith(f"{U}ES"):
            texto = texto[:-3] + "ÕES"

    return unicodedata.normalize("NFC", texto)
# =========================================================================
# TÉRMINO: normalizar_utf8_seguro
# =========================================================================


# =========================================================================
# INÍCIO: obter_logo_base64
# =========================================================================
def obter_logo_base64() -> str:
    caminhos_possiveis = [
        BASE_DIR / "static" / "img" / "Logotipo.png",
        Path.cwd() / "static" / "img" / "Logotipo.png",
        BASE_DIR / "static" / "img" / "logotipo.png",
        BASE_DIR / "Logotipo.png",
    ]
    for caminho in caminhos_possiveis:
        if caminho.is_file():
            with open(caminho, "rb") as f:
                b64 = base64.b64encode(f.read()).decode("utf-8")
                return f"data:image/png;base64,{b64}"
    return ""
# =========================================================================
# TÉRMINO: obter_logo_base64
# =========================================================================

# =========================================================================
# INÍCIO: format_currency_br
# =========================================================================
def format_currency_br(val):
    try:
        n = float(val) if val is not None else 0.0
        return f"R$ {n:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:
        return "R$ 0,00"
# =========================================================================
# TÉRMINO: format_currency_br
# =========================================================================


# =========================================================================
# INÍCIO: parse_date_to_sql
# =========================================================================
def parse_date_to_sql(val: Any) -> Optional[str]:
    """Converte DD/MM/AAAA ou YYYY-MM-DD para YYYY-MM-DD. Retorna None para valores vazios."""
    if not val:
        return None
    s = str(val).strip()
    if not s or s.lower() in ["none", "null", "undefined"]:
        return None
    if len(s) >= 10 and s[4] == '-' and s[7] == '-':
        return s[:10]
    partes = s.split("/")
    if len(partes) == 3 and len(partes[2]) == 4:
        return f"{partes[2]}-{partes[1].zfill(2)}-{partes[0].zfill(2)}"
    return None
# =========================================================================
# TÉRMINO: parse_date_to_sql
# =========================================================================


# =========================================================================
# INÍCIO: parse_float_sql
# =========================================================================
def parse_float_sql(val: Any) -> float:
    """Converte strings com R$, vírgulas e pontos para float seguro."""
    if val is None:
        return 0.0
    try:
        if isinstance(val, (int, float)):
            return float(val)
        s = str(val).replace("R$", "").strip()
        if not s:
            return 0.0
        if "," in s and "." in s:
            if s.rfind(",") > s.rfind("."):
                s = s.replace(".", "").replace(",", ".")
            else:
                s = s.replace(",", "")
        elif "," in s:
            s = s.replace(",", ".")
        return float(s)
    except Exception:
        return 0.0
# =========================================================================
# TÉRMINO: parse_float_sql
# =========================================================================


# =========================================================================
# INÍCIO: buscar_primeira_coluna_texto
# =========================================================================
def buscar_primeira_coluna_texto(cur, tabela: str, colunas_preferenciais: list) -> list:
    """Carrega dados para datalists de forma segura sem quebrar caso a coluna mude."""
    try:
        cur.execute(f"SELECT * FROM {tabela} LIMIT 0")
        colunas_reais = [desc[0].lower() for desc in (cur.description or [])]
        col_alvo = next((col for col in colunas_preferenciais if col.lower() in colunas_reais), None)
        if not col_alvo and colunas_reais:
            candidatos = [c for c in colunas_reais if c != 'id']
            col_alvo = candidatos[0] if candidatos else colunas_reais[0]
        if col_alvo:
            cur.execute(f'SELECT DISTINCT "{col_alvo}" AS valor FROM {tabela} WHERE "{col_alvo}" IS NOT NULL AND TRIM("{col_alvo}"::text) <> \'\' ORDER BY 1 ASC')
            return [normalizar_utf8_seguro(r["valor"]).strip() for r in (cur.fetchall() or []) if str(r.get("valor", "")).strip()]
    except Exception:
        pass
    return []
# =========================================================================
# TÉRMINO: buscar_primeira_coluna_texto
# =========================================================================


# =========================================================================
# INÍCIO: sanitizar_estrutura_utf8
# =========================================================================
def sanitizar_estrutura_utf8(dado: Any) -> Any:
    """Aplica normalizar_utf8_seguro recursivamente em dicionários, listas e strings."""
    if isinstance(dado, str):
        return normalizar_utf8_seguro(dado)
    if isinstance(dado, list):
        return [sanitizar_estrutura_utf8(item) for item in dado]
    if isinstance(dado, dict):
        return {
            normalizar_utf8_seguro(k) if isinstance(k, str) else k: sanitizar_estrutura_utf8(v)
            for k, v in dado.items()
        }
    return dado
# =========================================================================
# TÉRMINO: sanitizar_estrutura_utf8
# =========================================================================


# =========================================================================
# INÍCIO: Gerador Sequencial Seguro no PostgreSQL (Evita Sobrescrita)
# =========================================================================
def gerar_proximo_numero_sac_postgres(cur, col_chamado_real: str, ano_str: str) -> str:
    """Bloqueia a sequência do ano durante a transação e gera o próximo SAC-AAAA-NNNN."""
    chave_lock = int(ano_str) if ano_str.isdigit() else 2026
    cur.execute("SELECT pg_advisory_xact_lock(%s)", (chave_lock,))

    prefixo = f"SAC-{ano_str}-"
    cur.execute(
        f'SELECT "{col_chamado_real}" AS ch FROM chamados WHERE "{col_chamado_real}" LIKE %s',
        (f"{prefixo}%",)
    )
    maior_seq = 0
    for row in (cur.fetchall() or []):
        ch_val = str(row.get("ch") or "").strip()
        partes = ch_val.split("-")
        if len(partes) == 3 and partes[2].isdigit():
            maior_seq = max(maior_seq, int(partes[2]))

    proximo_seq = maior_seq + 1
    return f"{prefixo}{str(proximo_seq).zfill(4)}"
# =========================================================================
# TÉRMINO: Gerador Sequencial Seguro no PostgreSQL
# =========================================================================


# =========================================================================
# INÍCIO: carregar_dados_iniciais_banco (Equivalente à rota GET /)
# =========================================================================
def carregar_dados_iniciais_banco() -> Dict[str, Any]:
    usuarios = []
    lista_clientes = []
    formas_pgto = []
    problemas = []
    descricoes = []
    chamados_raw = []

    with get_db_connection(autocommit=True) as conn:
        with conn.cursor() as cur:
            # 1. Usuários
            try:
                cur.execute("SELECT id, nome, usuario, senha, acesso FROM usuarios ORDER BY nome ASC")
                usuarios = [sanitizar_estrutura_utf8(dict(u)) for u in (cur.fetchall() or [])]
            except Exception:
                try:
                    cur.execute("SELECT nome, usuario, senha, acesso FROM usuarios ORDER BY nome ASC")
                    usuarios = [sanitizar_estrutura_utf8(dict(u)) for u in (cur.fetchall() or [])]
                except Exception:
                    usuarios = []

            # 2. Clientes
            try:
                cur.execute("""
                    SELECT id as linha, 
                           COALESCE(cliente, '') as cliente, 
                           COALESCE(local, '') as local, 
                           COALESCE(local_interno, '') as "localInterno", 
                           COALESCE(maquina, '') as maquina, 
                           COALESCE(modelo_maquina, '') as "modeloMaquina", 
                           COALESCE(filial_responsavel, '') as "filialResponsavel" 
                    FROM clientes 
                    ORDER BY cliente ASC
                """)
                lista_clientes = [sanitizar_estrutura_utf8(dict(c)) for c in (cur.fetchall() or [])]
            except Exception:
                lista_clientes = []

            # 3. Listas dinâmicas a partir das tabelas dedicadas
            descricoes = buscar_primeira_coluna_texto(cur, "produtos", ["descricao", "produto", "nome", "item"])
            problemas = buscar_primeira_coluna_texto(cur, "problemas", ["problema", "descricao", "nome", "motivo"])
            formas_pgto = buscar_primeira_coluna_texto(cur, "formas_pgt", ["forma_pgt", "forma", "descricao", "nome"])

            # 4. Chamados
            cur.execute("""
                SELECT id as linha, 
                       COALESCE(chamado, '') as chamado, 
                       COALESCE(to_char(data, 'DD/MM/YYYY'), '') as data,
                       COALESCE(cliente, '') as cliente, 
                       COALESCE(local_interno, '') as "localInterno", 
                       COALESCE(cidade, '') as cidade, 
                       COALESCE(descricao, '') as descricao, 
                       COALESCE(produto, '') as produto, 
                       COALESCE(to_char(data_transacao, 'DD/MM/YYYY'), '') as "dataTransacao", 
                       COALESCE(hora_transacao::text, '') as "horaTransacao", 
                       COALESCE(valor, 0) as valor, 
                       COALESCE(nome_sobrenome, '') as "nomeSobrenome", 
                       COALESCE(celular, '') as celular, 
                       COALESCE(problemas, '') as problemas, 
                       COALESCE(forma_pgto, '') as "formaPgto", 
                       COALESCE(reembolso, '') as reembolso, 
                       COALESCE(pix, '') as pix, 
                       COALESCE(atendente, '') as atendente, 
                       COALESCE(data_hora_lancamento, '') as "dataHoraLancamento", 
                       COALESCE(reembolso_realizado, 'Não') as "reembolsoRealizado", 
                       COALESCE(financeiro_responsavel, '') as "financeiroResponsavel", 
                       COALESCE(observacao, '') as observacao
                FROM chamados 
                ORDER BY id DESC
            """)
            chamados_raw = cur.fetchall() or []

    if not descricoes:
        descricoes = sorted(list(set([normalizar_utf8_seguro(c.get("descricao", "")).strip() for c in chamados_raw if str(c.get("descricao", "")).strip()])))
    if not problemas:
        problemas = sorted(list(set([normalizar_utf8_seguro(c.get("problemas", "")).strip() for c in chamados_raw if str(c.get("problemas", "")).strip()])))
    if not formas_pgto:
        formas_pgto = sorted(list(set([normalizar_utf8_seguro(c.get("formaPgto", "")).strip() for c in chamados_raw if str(c.get("formaPgto", "")).strip()])))

    maior_sac_ano = {}
    chamados_formatados = []
    for c in chamados_raw:
        item = sanitizar_estrutura_utf8(dict(c))
        item["valor"] = format_currency_br(item.get("valor", 0))
        chamados_formatados.append(item)

        ch_str = str(item.get("chamado", ""))
        if ch_str.startswith("SAC-"):
            partes = ch_str.split("-")
            if len(partes) == 3 and partes[2].isdigit():
                ano, seq = partes[1], int(partes[2])
                maior_sac_ano[ano] = max(maior_sac_ano.get(ano, 0), seq)

    cidades = sorted(list(set([c["filialResponsavel"] for c in lista_clientes if c.get("filialResponsavel")])))

    return sanitizar_estrutura_utf8({
        "clientes": [{"cliente": c.get("cliente", ""), "local": c.get("localInterno", ""), "cidade": c.get("filialResponsavel", "")} for c in lista_clientes],
        "cadastro_clientes": lista_clientes,
        "formas_pagamento": sorted(list(set(formas_pgto))),
        "formas_pgt": sorted(list(set(formas_pgto))),
        "produtos": sorted(list(set(descricoes))),
        "descricoes": sorted(list(set(descricoes))),
        "problemas": sorted(list(set(problemas))),
        "cidades": cidades,
        "usuarios": usuarios,
        "maior_sac_ano": maior_sac_ano,
        "chamados": chamados_formatados
    })
# =========================================================================
# TÉRMINO: carregar_dados_iniciais_banco
# =========================================================================


# =========================================================================
# INÍCIO: executar_sync_tempo_real (Equivalente à rota GET /api/sync)
# =========================================================================
def executar_sync_tempo_real() -> Dict[str, Any]:
    try:
        with get_db_connection(autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT id as linha, 
                           COALESCE(chamado, '') as chamado, 
                           COALESCE(to_char(data, 'DD/MM/YYYY'), '') as data,
                           COALESCE(cliente, '') as cliente, 
                           COALESCE(local_interno, '') as "localInterno", 
                           COALESCE(cidade, '') as cidade, 
                           COALESCE(descricao, '') as descricao, 
                           COALESCE(produto, '') as produto, 
                           COALESCE(to_char(data_transacao, 'DD/MM/YYYY'), '') as "dataTransacao", 
                           COALESCE(hora_transacao::text, '') as "horaTransacao", 
                           COALESCE(valor, 0) as valor, 
                           COALESCE(nome_sobrenome, '') as "nomeSobrenome", 
                           COALESCE(celular, '') as celular, 
                           COALESCE(problemas, '') as problemas, 
                           COALESCE(forma_pgto, '') as "formaPgto", 
                           COALESCE(reembolso, '') as reembolso, 
                           COALESCE(pix, '') as pix, 
                           COALESCE(atendente, '') as atendente, 
                           COALESCE(data_hora_lancamento, '') as "dataHoraLancamento", 
                           COALESCE(reembolso_realizado, 'Não') as "reembolsoRealizado", 
                           COALESCE(financeiro_responsavel, '') as "financeiroResponsavel", 
                           COALESCE(observacao, '') as observacao
                    FROM chamados 
                    ORDER BY id DESC
                """)
                chamados_raw = cur.fetchall() or []

        maior_sac_ano = {}
        chamados_formatados = []
        for c in chamados_raw:
            item = sanitizar_estrutura_utf8(dict(c))
            item["valor"] = format_currency_br(item.get("valor", 0))
            chamados_formatados.append(item)

            ch_str = str(item.get("chamado", ""))
            if ch_str.startswith("SAC-"):
                partes = ch_str.split("-")
                if len(partes) == 3 and partes[2].isdigit():
                    ano, seq = partes[1], int(partes[2])
                    maior_sac_ano[ano] = max(maior_sac_ano.get(ano, 0), seq)

        return sanitizar_estrutura_utf8({
            "status": "success",
            "chamados": chamados_formatados,
            "maior_sac_ano": maior_sac_ano
        })
    except Exception as e:
        return {"status": "error", "detail": str(e), "message": str(e)}
# =========================================================================
# TÉRMINO: executar_sync_tempo_real
# =========================================================================


# =========================================================================
# INÍCIO: processar_acao_banco (Equivalente à rota POST /api/action)
# =========================================================================
def processar_acao_banco(payload_bruto: Dict[str, Any]) -> Dict[str, Any]:
    payload: Dict[str, Any] = sanitizar_estrutura_utf8(payload_bruto or {})
    acao = (payload.get("acao") or payload.get("action") or payload.get("tipo") or "").lower().strip()

    conn = None
    try:
        conn = get_db_connection(autocommit=False)
        with conn.cursor() as cur:

            # =========================================================================
            # 1. INSERIR OU EDITAR NA TABELA chamados (COM TRAVA ANTI-SOBRESCRITA)
            # =========================================================================
            if acao in ["inserir", "editar"]:
                chamado_informado = normalizar_utf8_seguro(payload.get("Chamado") or payload.get("chamado") or "").strip()
                data_sql = parse_date_to_sql(payload.get("Data") or payload.get("data")) or datetime.now().strftime("%Y-%m-%d")
                dt_transacao_sql = parse_date_to_sql(payload.get("Data da Transação") or payload.get("data_transacao") or payload.get("dataTransacao"))

                hr_tr = payload.get("Hora da Transação") or payload.get("hora_transacao") or payload.get("horaTransacao")
                hr_tr_sql = str(hr_tr).strip() if hr_tr and str(hr_tr).strip() else None

                valor_sql = parse_float_sql(payload.get("Valor") if "Valor" in payload else payload.get("valor", 0))

                cur.execute("SELECT * FROM chamados LIMIT 0")
                colunas_reais = [desc[0] for desc in (cur.description or [])]
                mapa_colunas = {c.lower(): c for c in colunas_reais}
                col_chamado_real = mapa_colunas.get("chamado", "chamado")

                if acao == "inserir":
                    ano_chamado = data_sql[:4] if len(data_sql) >= 4 else datetime.now().strftime("%Y")
                    if chamado_informado.startswith("SAC-") and len(chamado_informado.split("-")) == 3:
                        ano_chamado = chamado_informado.split("-")[1]
                    chamado_num = gerar_proximo_numero_sac_postgres(cur, col_chamado_real, ano_chamado)
                else:
                    if not chamado_informado:
                        raise ValueError("O número do chamado é obrigatório para edição.")
                    chamado_num = chamado_informado

                dados_canonicos = {
                    "chamado": chamado_num,
                    "data": data_sql,
                    "cliente": normalizar_utf8_seguro(payload.get("Cliente") or payload.get("cliente") or "").strip(),
                    "local_interno": normalizar_utf8_seguro(payload.get("Local Interno") or payload.get("local_interno") or payload.get("localInterno") or "").strip(),
                    "cidade": normalizar_utf8_seguro(payload.get("Cidade") or payload.get("cidade") or "").strip(),
                    "descricao": normalizar_utf8_seguro(payload.get("Descrição") or payload.get("descricao") or "").strip(),
                    "produto": normalizar_utf8_seguro(payload.get("Produto") or payload.get("produto") or "").strip(),
                    "data_transacao": dt_transacao_sql,
                    "hora_transacao": hr_tr_sql,
                    "valor": valor_sql,
                    "nome_sobrenome": normalizar_utf8_seguro(payload.get("Nome/Sobrenome") or payload.get("Nome Sobrenome") or payload.get("nome_sobrenome") or "").strip(),
                    "celular": normalizar_utf8_seguro(payload.get("Celular") or payload.get("celular") or "").strip(),
                    "problemas": normalizar_utf8_seguro(payload.get("Problemas") or payload.get("problemas") or "").strip(),
                    "forma_pgto": normalizar_utf8_seguro(payload.get("Forma de Pagamento") or payload.get("forma_pgto") or payload.get("formaPgto") or "").strip(),
                    "reembolso": normalizar_utf8_seguro(payload.get("Reembolso") or payload.get("reembolso") or "").strip(),
                    "pix": normalizar_utf8_seguro(payload.get("Pix - Reembolso") or payload.get("pix") or "").strip(),
                    "atendente": normalizar_utf8_seguro(payload.get("Atendente") or payload.get("atendente") or "").strip(),
                    "data_hora_lancamento": normalizar_utf8_seguro(payload.get("Data/Hora do lançamento") or payload.get("data_hora_lancamento") or datetime.now().strftime("%d/%m/%Y %H:%M:%S")).strip(),
                    "reembolso_realizado": normalizar_utf8_seguro(payload.get("Reembolso Realizado") or payload.get("reembolso_realizado") or "Não").strip(),
                    "financeiro_responsavel": normalizar_utf8_seguro(payload.get("Financeiro Responsavel") or payload.get("financeiro_responsavel") or "").strip(),
                    "observacao": normalizar_utf8_seguro(payload.get("Observação") or payload.get("observacao") or "").strip()
                }

                if acao == "inserir":
                    cols_sql = []
                    vals_sql = []
                    placeholders = []
                    for k, v in dados_canonicos.items():
                        if k in mapa_colunas:
                            col_banco = mapa_colunas[k]
                            cols_sql.append(f'"{col_banco}"')
                            vals_sql.append(v)
                            placeholders.append("%s")

                    query = f'INSERT INTO chamados ({", ".join(cols_sql)}) VALUES ({", ".join(placeholders)})'
                    cur.execute(query, tuple(vals_sql))
                else:
                    sets = []
                    vals_sql = []
                    for k, v in dados_canonicos.items():
                        if k != "chamado" and k in mapa_colunas:
                            col_banco = mapa_colunas[k]
                            sets.append(f'"{col_banco}" = %s')
                            vals_sql.append(v)

                    vals_sql.append(chamado_num)
                    query = f'UPDATE chamados SET {", ".join(sets)} WHERE "{col_chamado_real}" = %s'
                    cur.execute(query, tuple(vals_sql))

                conn.commit()
                return {
                    "status": "success",
                    "chamado": chamado_num,
                    "message": f"Chamado {chamado_num} gravado com sucesso no banco."
                }

            # =========================================================================
            # 2. EXCLUIR NA TABELA chamados
            # =========================================================================
            elif acao in ["excluir", "excluir_sac"]:
                chamado_num = normalizar_utf8_seguro(payload.get("Chamado") or payload.get("chamado") or "").strip()
                if not chamado_num:
                    raise ValueError("Número do chamado ausente para exclusão.")

                cur.execute("SELECT * FROM chamados LIMIT 0")
                colunas_reais = [desc[0] for desc in (cur.description or [])]
                mapa_colunas = {c.lower(): c for c in colunas_reais}
                col_chamado_real = mapa_colunas.get("chamado", "chamado")

                cur.execute(f'DELETE FROM chamados WHERE "{col_chamado_real}" = %s', (chamado_num,))
                conn.commit()
                return {"status": "success", "message": f"Chamado {chamado_num} removido com sucesso do banco."}

            # =========================================================================
            # 3. CLIENTES
            # =========================================================================
            elif acao in ["inserir_cliente", "editar_cliente"]:
                cli = normalizar_utf8_seguro(payload.get("Cliente") or "").strip()
                loc = normalizar_utf8_seguro(payload.get("Local") or "").strip()
                loc_int = normalizar_utf8_seguro(payload.get("Local interno") or payload.get("local_interno") or "").strip()
                maq = normalizar_utf8_seguro(payload.get("Máquina") or payload.get("maquina") or "").strip()
                mod = normalizar_utf8_seguro(payload.get("Modelo de máquina") or payload.get("modelo_maquina") or "").strip()
                fil = normalizar_utf8_seguro(payload.get("Filial Responsavel") or payload.get("filial_responsavel") or "").strip()

                if acao == "inserir_cliente":
                    cur.execute("""
                        INSERT INTO clientes (cliente, local, local_interno, maquina, modelo_maquina, filial_responsavel)
                        VALUES (%s, %s, %s, %s, %s, %s)
                    """, (cli, loc, loc_int, maq, mod, fil))
                else:
                    cur.execute("""
                        UPDATE clientes SET cliente=%s, local=%s, local_interno=%s, maquina=%s, modelo_maquina=%s, filial_responsavel=%s
                        WHERE id = %s
                    """, (cli, loc, loc_int, maq, mod, fil, payload.get("linha")))
                conn.commit()
                return {"status": "success", "message": "Cliente salvo com sucesso."}

            elif acao == "excluir_cliente":
                linha_id = payload.get("linha")
                if linha_id:
                    cur.execute("DELETE FROM clientes WHERE id = %s", (linha_id,))
                else:
                    cli_del = normalizar_utf8_seguro(payload.get("Cliente") or "").strip()
                    loc_del = normalizar_utf8_seguro(payload.get("Local interno") or "").strip()
                    cur.execute("DELETE FROM clientes WHERE cliente = %s AND local_interno = %s", (cli_del, loc_del))
                conn.commit()
                return {"status": "success", "message": "Cliente excluído com sucesso."}

            # =========================================================================
            # 4. USUÁRIOS (INSERIR, EDITAR, EXCLUIR)
            # =========================================================================
            elif acao in ["inserir_usuario", "editar_usuario"]:
                nome_usr = normalizar_utf8_seguro(payload.get("nome") or payload.get("Nome") or "").strip()
                login_usr = normalizar_utf8_seguro(payload.get("usuario") or payload.get("Usuario") or "").strip().lower()
                senha_usr = normalizar_utf8_seguro(payload.get("senha") or payload.get("Senha") or "").strip()
                acesso_usr = normalizar_utf8_seguro(payload.get("acesso") or payload.get("Acesso") or "Atendente").strip()

                if not nome_usr or not login_usr or not senha_usr:
                    raise ValueError("Nome, usuário e senha numérica são obrigatórios.")
                if not senha_usr.isdigit():
                    raise ValueError("A senha deve conter apenas números.")
                if acesso_usr not in ["Geral", "Atendente"]:
                    acesso_usr = "Atendente"

                preposicoes = {"de", "da", "do", "das", "dos", "e"}
                partes_nome = nome_usr.split()
                nome_formatado = " ".join(
                    p.lower() if (i > 0 and p.lower() in preposicoes) else p.capitalize()
                    for i, p in enumerate(partes_nome)
                )

                cur.execute("SELECT * FROM usuarios LIMIT 0")
                cols_usr = [d[0].lower() for d in (cur.description or [])]
                tem_id = "id" in cols_usr

                if acao == "inserir_usuario":
                    cur.execute("SELECT 1 FROM usuarios WHERE LOWER(TRIM(usuario)) = %s", (login_usr,))
                    if cur.fetchone():
                        raise ValueError(f"O usuário '{login_usr}' já está cadastrado.")
                    cur.execute("""
                        INSERT INTO usuarios (nome, usuario, senha, acesso)
                        VALUES (%s, %s, %s, %s)
                    """, (nome_formatado, login_usr, senha_usr, acesso_usr))
                else:
                    usr_id = payload.get("id")
                    usuario_original = normalizar_utf8_seguro(payload.get("usuarioOriginal") or login_usr).strip().lower()

                    if tem_id and usr_id:
                        cur.execute("""
                            UPDATE usuarios
                            SET nome = %s, usuario = %s, senha = %s, acesso = %s
                            WHERE id = %s
                        """, (nome_formatado, login_usr, senha_usr, acesso_usr, usr_id))
                    else:
                        cur.execute("""
                            UPDATE usuarios
                            SET nome = %s, usuario = %s, senha = %s, acesso = %s
                            WHERE LOWER(TRIM(usuario)) = %s
                        """, (nome_formatado, login_usr, senha_usr, acesso_usr, usuario_original))

                conn.commit()
                return {"status": "success", "message": f"Usuário '{login_usr}' salvo com sucesso."}

            elif acao == "excluir_usuario":
                usr_id = payload.get("id")
                login_del = normalizar_utf8_seguro(payload.get("usuario") or "").strip().lower()

                cur.execute("SELECT * FROM usuarios LIMIT 0")
                cols_usr = [d[0].lower() for d in (cur.description or [])]
                tem_id = "id" in cols_usr

                if tem_id and usr_id:
                    cur.execute("DELETE FROM usuarios WHERE id = %s", (usr_id,))
                elif login_del:
                    cur.execute("DELETE FROM usuarios WHERE LOWER(TRIM(usuario)) = %s", (login_del,))
                else:
                    raise ValueError("Identificador do usuário ausente para exclusão.")

                conn.commit()
                return {"status": "success", "message": f"Usuário '{login_del}' excluído com sucesso."}

    except Exception as e:
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        erro_formatado = traceback.format_exc()
        print(f"ERRO SQL EM processar_acao_banco:\n{erro_formatado}")
        return {"status": "error", "detail": str(e), "message": str(e)}
    finally:
        if conn:
            conn.close()

    return {"status": "ignored"}
# =========================================================================
# TÉRMINO: processar_acao_banco
# =========================================================================


# =========================================================================
# EXECUÇÃO PRINCIPAL DO STREAMLIT (PONTE BIDIRECIONAL COM FRONTEND)
# =========================================================================
def main():
    if "sac_state" not in st.session_state:
        try:
            st.session_state["sac_state"] = {
                "logo_base64_src": obter_logo_base64(),
                "dados_sac": carregar_dados_iniciais_banco(),
                "last_request_id": None,
                "api_response": None
            }
        except Exception:
            tb = traceback.format_exc()
            st.error("Erro ao conectar no banco de dados PostgreSQL/Supabase:")
            st.code(tb)
            return

    state = st.session_state["sac_state"]
    dados_sac = state["dados_sac"]
    dados_sac_json_str = json.dumps(dados_sac, default=str, ensure_ascii=False)
    dados_sac_b64 = base64.b64encode(dados_sac_json_str.encode("utf-8")).decode("ascii")
    total_chamados = len(dados_sac.get("chamados", []))

    supabase_url = st.secrets.get("SUPABASE_URL", os.getenv("SUPABASE_URL", "https://asptoykwjnpxwvnixslw.supabase.co"))
    supabase_key = st.secrets.get("SUPABASE_ANON_KEY", os.getenv("SUPABASE_ANON_KEY", ""))

    # Componente visual principal (NUNCA sofre rerun durante o sync de 8s = ZERO piscadas)
    evento_frontend = sac_component(
    logo_base64_src=state["logo_base64_src"],
    dados_sac_b64=dados_sac_b64,
    total_chamados_carregados=total_chamados,
    api_response=state["api_response"],
    supabase_url=supabase_url,
    supabase_key=supabase_key,
    key="painel_sac_principal"
)

    if isinstance(evento_frontend, dict):
        req_id = evento_frontend.get("request_id")
        endpoint = evento_frontend.get("endpoint")

        if req_id and req_id != state["last_request_id"]:
            state["last_request_id"] = req_id
            payload = evento_frontend.get("payload") or {}

            if endpoint == "/api/action":
                res = processar_acao_banco(payload)
                if res.get("status") == "success":
                    try:
                        state["dados_sac"] = carregar_dados_iniciais_banco()
                    except Exception:
                        pass
                state["api_response"] = {"request_id": req_id, "data": res}
                st.rerun()

            elif endpoint == "/api/sync":
                # Executa a consulta no PostgreSQL sem recarregar o componente principal
                res = executar_sync_tempo_real()
                state["api_response"] = {"request_id": req_id, "data": res}
                # Envia a resposta via postMessage direto para o iframe já aberto, sem st.rerun()!
                components.html(
                    f"""
                    <script>
                      const respPayload = {json.dumps({"type": "sac_sync_reply", "request_id": req_id, "data": res})};
                      const frames = window.parent.document.querySelectorAll('iframe');
                      frames.forEach(f => {{
                        try {{ f.contentWindow.postMessage(respPayload, '*'); }} catch (e) {{}}
                      }});
                    </script>
                    """,
                    height=0,
                    width=0,
                )


if __name__ == "__main__":
    main()

