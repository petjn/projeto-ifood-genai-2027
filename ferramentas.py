"""Funções do Comer Fora, usadas pelos botões do totem, pelo agente do celular e pelo painel.

O modelo (Gemini) NÃO responde de cabeça: ele só pode chamar os métodos públicos
da classe Ferramentas. Cada método devolve dados do catálogo (JSON) ou grava uma
ação no banco (fila, reserva, ativação de promoção).

- Catálogo (restaurantes, pratos, horários, promoções...): dados/comer_fora.json
- Ações e usuários: banco SQL. Local = SQLite (dados/comer_fora.sqlite).
  Publicado = Supabase (Postgres), via a variável DATABASE_URL.
"""

import json
import math
import os
import unicodedata
import re
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal

from sqlalchemy import create_engine, text

import agente
import rotas
import semantica

PASTA = Path(__file__).parent / "dados"
CATALOGO = json.loads((PASTA / "comer_fora.json").read_text(encoding="utf-8"))
RESTAURANTES = {r["id"]: r for r in CATALOGO["restaurantes"]}
DIAS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]

# Os mesmos tipos de benefício que o app do Comer Fora usa como filtro. "cashback" e "reserva" vêm do
# restaurante (programa de Giftback e aceita_reserva); os outros vêm das promoções (campo "beneficio").
BENEFICIOS = {
    "leve_2_pague_1": "Leve 2, pague 1",
    "cortesia": "Ganhe Cortesia",
    "cortesia_doce": "Ganhe Cortesia (Doce Grátis)",
    "cortesia_entrada": "Ganhe Cortesia (Entrada Grátis)",
    "cortesia_bebida": "Ganhe Cortesia (Bebida Grátis)",
    "desconto_no_local": "Desconto no Local",
    "junte_selos": "Junte selos",
    "reserva": "Reservas de mesa",
    "cashback": "Cashback",
}
CASHBACK = {g["restaurante_id"]: g for g in CATALOGO["giftback_programas"]}

# Listas fechadas para o modelo: viram "enum" no esquema que o Gemini recebe, então ele só escolhe opções que existem.
# "qualquer" = sem filtro (o Gemini não aceita opção vazia). Culinárias e bairros saem do próprio catálogo.
QUALQUER = "qualquer"
Culinaria = Literal[(QUALQUER,) + tuple(sorted({r["culinaria"] for r in CATALOGO["restaurantes"]}))]
Bairro = Literal[(QUALQUER,) + tuple(sorted({r["bairro"] for r in CATALOGO["restaurantes"]}))]
# "O que você pode aproveitar": comodidades físicas que o restaurante cadastra (campo "comodidades" do catálogo).
COMODIDADES = {
    "estacionamento_gratuito": "Estacionamento gratuito", "estacionamento_pago": "Estacionamento pago (valet)",
    "acessibilidade": "Acessibilidade", "familiar": "Familiar", "cadeirinha_infantil": "Cadeirinha infantil",
    "espaco_kids": "Espaço kids", "wifi": "Wi-fi", "aceita_vr": "Aceita VR", "area_externa": "Área externa/terraço",
    "pet_friendly": "Aceita pets", "musica_ao_vivo": "Música ao vivo",
}
Comodidade = Literal[tuple(COMODIDADES)]
# Ambiente de cada casa (tirado do texto "sobre"). Ordena, não corta: o mais parecido vem primeiro.
Ambiente = Literal["tranquilo", "animado", "intimista", "bom_para_trabalhar", "bom_para_grupos", "rapido"]
Beneficio = Literal[(QUALQUER,) + tuple(BENEFICIOS)]
Tag = Literal[QUALQUER, "vegetariano", "vegano", "sem_gluten", "sem_lactose",
              "leve", "refrescante", "picante", "gelado", "reforcado", "doce", "para_dividir"]
Modo = Literal["a_pe", "carro", "bicicleta"]


def _opcao(valor, tipo, nome):
    """Confere um valor de lista fechada. Devolve (valor ou "" se for 'qualquer', erro ou None)."""
    valor = valor or QUALQUER
    if valor not in tipo.__args__:
        return "", f"{nome} '{valor}' não existe. Opções: {', '.join(v for v in tipo.__args__ if v != QUALQUER)}"
    return ("" if valor == QUALQUER else valor), None


def banco_conecta(banco):
    """(True, "") ou (False, tipo do erro), sem mostrar a URL nem a senha. O erro completo vai só para o log."""
    try:
        with banco.connect() as c:
            c.execute(text("select 1"))
        return True, ""
    except Exception as erro:
        print(f"ERRO ao conectar no banco: {erro!r}", flush=True)
        return False, type(erro).__name__


def conectar_banco(url=None):
    url = url or os.environ.get("DATABASE_URL") or f"sqlite:///{PASTA / 'comer_fora.sqlite'}"
    return create_engine(url, pool_pre_ping=True)


def promocoes_do_copiloto(banco):
    """Promoções criadas pelo copiloto do restaurante e aprovadas pelo dono (ficam no banco, id 'cp...')."""
    def lista(valor):  # Postgres devolve lista; SQLite guarda texto JSON
        return json.loads(valor) if isinstance(valor, str) else list(valor or [])
    try:
        with banco.connect() as c:
            linhas = c.execute(text("select * from promocoes where id like 'cp%'")).mappings().all()
    except Exception as erro:  # banco fora: segue só com as promoções do catálogo (plano B)
        print(f"ERRO ao ler promoções do Copiloto (seguindo sem elas): {erro!r}", flush=True)
        return []
    return [{**l, "beneficio": l.get("beneficio") or ("desconto_no_local" if l["tipo"].startswith("desconto") else "cortesia"),
             "ativa": bool(l["ativa"]), "valor": float(l["valor"] or 0), "conta_minima": float(l["conta_minima"] or 0),
             "dias_semana": [int(d) for d in lista(l["dias_semana"])], "regras": lista(l["regras"]), "itens": lista(l.get("itens")),
             "valido_de": str(l["valido_de"]), "valido_ate": str(l["valido_ate"])} for l in linhas]


def pratos_do_restaurante(banco, restaurante_id):
    """Cardápio importado por foto (no banco, id 'fp...') se existir; senão, o do catálogo."""
    try:
        with banco.connect() as c:
            linhas = c.execute(text("select * from pratos where id like 'fp%' and restaurante_id = :r"), {"r": restaurante_id}).mappings().all()
    except Exception as erro:  # banco fora: segue com o catálogo (plano B)
        print(f"ERRO ao ler o cardápio do banco (seguindo com o catálogo): {erro!r}", flush=True)
        linhas = []
    if linhas:
        return [_prato_do_banco(l) for l in linhas]
    return [p for p in CATALOGO["pratos"] if p["restaurante_id"] == restaurante_id]


def _prato_do_banco(linha):
    def lista(valor):  # Postgres devolve lista; SQLite guarda texto JSON
        return json.loads(valor) if isinstance(valor, str) else list(valor or [])
    return {**linha, "preco": float(linha["preco"]), "tags": lista(linha["tags"]), "ingredientes": lista(linha.get("ingredientes")),
            "embedding": json.loads(linha["embedding"]) if linha.get("embedding") else None}


def todos_os_pratos(banco):
    """{restaurante_id: pratos} de todos os restaurantes, com uma consulta só ao banco (para buscar_prato).
    Se o banco falhar, usa só o catálogo (plano B) e escreve o erro no log."""
    por_foto = {}
    try:
        with banco.connect() as c:
            linhas = c.execute(text("select * from pratos where id like 'fp%'")).mappings().all()
        for l in linhas:
            por_foto.setdefault(l["restaurante_id"], []).append(_prato_do_banco(l))
    except Exception as erro:
        print(f"ERRO ao ler cardápios por foto (seguindo só com o catálogo): {erro!r}", flush=True)
        por_foto = {}
    cardapios = {}
    for p in CATALOGO["pratos"]:
        cardapios.setdefault(p["restaurante_id"], []).append(p)
    return {**cardapios, **por_foto}  # o cardápio por foto substitui o do catálogo


# ----------------------------------------------------------------- utilidades

def _normalizar(texto):
    """'Varanda Rio Vermelho' -> 'varanda rio vermelho'; 'Baião' -> 'baiao' (para comparar sem acento e maiúscula)."""
    texto = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return texto.lower().strip()


def senha_da_fila(id_da_entrada):
    """Senha curta que a pessoa ouve e o painel mostra, guardada dentro do id: 'fC12-3a9f0b' -> 'C12'.
    Entradas antigas (id sem '-') mostram o id como está."""
    texto = str(id_da_entrada or "")
    return texto[1:].split("-")[0] if "-" in texto else texto


def texto_da_espera(posicao, espera_min):
    """'Você é o próximo!' no lugar de 'posição 1, espera de uns 0 min'."""
    if posicao and int(posicao) <= 1:
        return "Você é o próximo!" + (f" A espera é de uns {espera_min} min." if espera_min else "")
    if not espera_min:
        return f"Posição {posicao}. Deve ser rapidinho."
    return f"Posição {posicao}, espera de uns {espera_min} min."


def _digitos(telefone):
    return "".join(c for c in str(telefone or "") if c.isdigit())[-11:]


# Validação no código (vale para totem, celular, agente e painel; o modelo não consegue pular).
MAX_PESSOAS = 10  # padrão do Comer Fora
MAX_NOME = 30  # nome para chamar: cabe no painel da entrada e é falado em voz alta
DDDS = {*range(11, 20), 21, 22, 24, 27, 28, *range(31, 36), 37, 38, *range(41, 50), 51, 53, 54, 55,
        *range(61, 70), 71, 73, 74, 75, 77, 79, *range(81, 90), *range(91, 100)}
ERRO_TELEFONE = "telefone deve ser um celular com DDD, ex.: (11) 91234-5678"


def celular(telefone):
    """(telefone no formato +55 11 91234-5678, erro). Vazio = ("", None). Aceita máscara e +55; recusa número gigante,
    letras, DDD inexistente e fixo (celular brasileiro tem 11 dígitos com DDD e começa com 9)."""
    texto = str(telefone or "").strip()
    if not texto:
        return "", None
    d = "".join(c for c in texto if c.isdigit())
    if len(texto) > 20 or any(c not in "0123456789 ()-+." for c in texto):
        return "", ERRO_TELEFONE
    if len(d) == 13 and d.startswith("55"):
        d = d[2:]
    if len(d) != 11 or int(d[:2]) not in DDDS or d[2] != "9":
        return "", ERRO_TELEFONE
    return f"+55 {d[:2]} {d[2:7]}-{d[7:]}", None


def nome_para_chamar(nome):
    """(nome limpo, erro). Espaços repetidos saem; mais de MAX_NOME caracteres é recusado (vale para totem e Voltinha)."""
    nome = " ".join(str(nome or "").split())
    if len(nome) > MAX_NOME:
        return nome, f"o nome para chamar pode ter até {MAX_NOME} caracteres; peça um nome mais curto ou apelido"
    return nome or "Cliente", ""


def numero_de_pessoas(pessoas, permitir_zero=False):
    """(pessoas como inteiro, erro). De 1 a 10; 0 só onde quer dizer "não sei" (ver promoções)."""
    try:
        n = int(pessoas or 0)
    except (TypeError, ValueError):
        return 0, f"número de pessoas deve ser de 1 a {MAX_PESSOAS}"
    if (permitir_zero and n == 0) or 1 <= n <= MAX_PESSOAS:
        return n, None
    return 0, f"número de pessoas deve ser de 1 a {MAX_PESSOAS} (padrão do Comer Fora); para mais pessoas, falar com o restaurante"


# Palavras que dizem quantas pessoas são. Na conversa com o Voltinha, fila e reserva só seguem se a pessoa falou a quantidade:
# o modelo não pode supor "2" (pedido do Petkovic). Na dúvida, o agente pergunta; nunca grava número inventado.
_N = r"(?:[1-9]|10|um|uma|dois|duas|tr[eê]s|quatro|cinco|seis|sete|oito|nove|dez)"
QUANTIDADES = [  # "às 8" ou "uma mesa" não contam: precisa estar claro que é gente
    rf"\b{_N}\s*(?:pessoas?|adultos?|lugares|de n[oó]s)\b",
    rf"\b(?:para|pra|somos|seremos)\s+(?:n[oó]s\s+)?{_N}\b(?!\s*(?:h\b|hs?\b|:|horas?))",
    r"\b(?:casal|sozinh[oa]|s[oó] eu|eu e)\b",
    rf"^\s*{_N}\s*[.!]?\s*$",
]


def pessoas_foram_ditas(falas):
    """True se alguma fala da pessoa diz quantas pessoas são ("4 pessoas", "para duas", "somos 3", "casal", "eu e minha mãe")."""
    return any(re.search(padrao, f.lower()) for f in falas for padrao in QUANTIDADES)


_HORA = r"(?:[01]?\d|2[0-3]|uma|duas|tr[eê]s|quatro|cinco|seis|sete|oito|nove|dez|onze|doze)"
HORARIOS = [  # "almoço", "jantar" ou "mais tarde" não contam: precisa ter a hora
    r"\b(?:[01]?\d|2[0-3])\s*(?::|h)\s*[0-5]\d\b",                      # 20:00, 19h30
    r"\b(?:[01]?\d|2[0-3])\s*(?:h|hs|horas?)\b",                          # 20h, 8 horas
    rf"\b(?:[àa]s|pras|pelas?|umas|l[aá] pelas?)\s+{_HORA}\b(?!\s*(?:pessoas?|adultos?|lugares|mesas?|de n[oó]s))",  # às 8
    rf"\b{_HORA}\s+(?:e meia\s+)?da\s+(?:manh[aã]|tarde|noite)\b",       # 8 da noite
    r"\bmei[oa][- ](?:dia|noite)\b",
]


def horario_foi_dito(falas):
    """True se alguma fala da pessoa diz a hora ("às 20h", "19:30", "lá pelas oito", "8 da noite", "meio-dia")."""
    return any(re.search(padrao, f.lower()) for f in falas for padrao in HORARIOS)


_NUMEROS = {"uma": 1, "duas": 2, "tres": 3, "três": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9,
            "dez": 10, "onze": 11, "doze": 12}


def horas_ditas(falas):
    """Horários que a pessoa disse, como "HH:MM" ("às 8" vale 08:00 e 20:00; "8 da noite" = 20:00; "19h30" = 19:30;
    "meio-dia" = 12:00). A reserva só aceita um destes ou um horário livre oferecido antes da última fala dela."""
    horas = set()
    num = r"([01]?\d|2[0-3]|uma|duas|tr[eê]s|quatro|cinco|seis|sete|oito|nove|dez|onze|doze)"
    for fala in falas:
        t = fala.lower()
        if re.search(r"\bmei[oa][- ]dia\b", t):
            horas.add("12:00")
        if re.search(r"\bmei[oa][- ]noite\b", t):
            horas.add("00:00")
        achados = re.finditer(
            rf"\b{num}\s*(?:(?::|h)\s*([0-5]\d)\b|(h|hs|horas?)\b|(?=\s+e meia\b|\s+da\s+(?:manh|tarde|noite)))"
            rf"(\s+e meia)?(?:\s+da\s+(manh[aã]|tarde|noite))?", t)
        for m in achados:
            h = int(m.group(1)) if m.group(1).isdigit() else _NUMEROS[m.group(1)]
            minuto = m.group(2) or ("30" if m.group(4) else "00")
            periodo = m.group(5) or ""
            if periodo.startswith(("tarde", "noite")) and h < 12:
                opcoes = [h + 12]
            elif periodo.startswith("manh") or h >= 13 or h == 0:
                opcoes = [h]
            else:
                opcoes = [h, (h + 12) % 24]  # "às 8" ou "8h": de manhã ou de noite
            horas.update(f"{x:02d}:{minuto}" for x in opcoes)
        for m in re.finditer(rf"\b(?:[àa]s|pras|pelas?|umas|l[aá] pelas?)\s+{num}\b(?!\s*(?:pessoas?|adultos?|lugares|mesas?|de n[oó]s|h\b|hs\b|horas?\b|:))(\s+e meia)?", t):
            h = int(m.group(1)) if m.group(1).isdigit() else _NUMEROS[m.group(1)]
            minuto = "30" if m.group(2) else "00"
            horas.update(f"{x:02d}:{minuto}" for x in ([h] if h >= 13 or h == 0 else [h, (h + 12) % 24]))
    return horas


SEMANA = ["segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo"]


def dias_ditos(falas, agora):
    """Dias que a pessoa disse ("hoje", "hoje à noite", "amanhã", "depois de amanhã", "sexta", "dia 5", "05/12"), como
    datas AAAA-MM-DD. Conjunto vazio = ela ainda não disse o dia (só "às 20h" não basta: pode ser hoje ou outro dia)."""
    hoje, dias = agora.date(), set()
    for fala in falas:
        t = _normalizar(fala)
        if re.search(r"\b(?:hoje|hj|agora|daqui a pouco|esta noite|essa noite|hoje a noite)\b", t):
            dias.add(hoje)
        if re.search(r"\bdepois de amanha\b", t):
            dias.add(hoje + timedelta(days=2))
        if re.search(r"(?<!depois de )\bamanha\b", t):
            dias.add(hoje + timedelta(days=1))
        for i, nome in enumerate(SEMANA):  # o próximo dia com esse nome (hoje, se for hoje)
            if re.search(rf"\b{nome}(?:-feira| feira)?\b", t):
                dias.add(hoje + timedelta(days=(i - hoje.weekday()) % 7))
        for d, m in re.findall(r"\b([0-3]?\d)/([01]?\d)\b", t):  # 05/12
            try:
                data = date(hoje.year, int(m), int(d))
                dias.add(data if data >= hoje else date(hoje.year + 1, int(m), int(d)))
            except ValueError:
                pass
        for d in re.findall(r"\bdia\s+([0-3]?\d)\b(?!\s*(?:pessoas?|horas?|h\b))", t):  # dia 5
            try:
                data = date(hoje.year, hoje.month, int(d))
                if data < hoje:
                    data = date(hoje.year + (hoje.month == 12), hoje.month % 12 + 1, int(d))
                dias.add(data)
            except ValueError:
                pass
    return {d.isoformat() for d in dias}


def _distancia_m(a, b):
    """Distância em linha reta (metros) entre dois restaurantes."""
    lat1, lng1, lat2, lng2 = map(math.radians, [a["lat"], a["lng"], b["lat"], b["lng"]])
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return int(6371000 * 2 * math.asin(math.sqrt(h)))


def _minutos(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def detalhe_do_beneficio(p):
    """O benefício com valor e condição, como o app mostra: 'Desconto no Local: R$ 40 a partir de R$ 500 de consumo'."""
    rotulo = BENEFICIOS.get(p.get("beneficio"), "Promoção")
    if p.get("beneficio") == "desconto_no_local":
        if p["tipo"] == "desconto_percentual":
            texto = f"{p['valor']:.0f}% de desconto"
        else:
            texto = f"R$ {p['valor']:.0f} de desconto"
        if p.get("conta_minima"):
            texto += f" a partir de R$ {p['conta_minima']:.0f} de consumo"
        texto = f"{rotulo}: {texto}"
    else:
        texto = p["titulo"] if p["titulo"].lower().startswith(rotulo.lower()) else f"{rotulo}: {p['titulo']}"
    if p.get("hora_inicio"):
        texto += f" (só das {p['hora_inicio']} às {p['hora_fim']})"
    if p.get("itens"):
        texto += f" (só produtos selecionados: {', '.join(p['itens'])})"
    return texto


def promocao_valida(promo, agora, pessoas=None):
    """Devolve (True, '') se a promoção vale agora, ou (False, motivo)."""
    hoje = agora.date().isoformat()
    if hoje < promo["valido_de"]:
        return False, f"só começa em {promo['valido_de']}"
    if hoje > promo["valido_ate"]:
        return False, f"encerrada em {promo['valido_ate']}"
    if not promo["ativa"]:
        return False, "promoção desativada pelo restaurante"
    if agora.isoweekday() not in promo["dias_semana"]:
        return False, "não vale neste dia da semana"
    if promo["hora_inicio"] and not (_minutos(promo["hora_inicio"]) <= _minutos(agora.strftime("%H:%M")) < _minutos(promo["hora_fim"])):
        return False, f"só vale das {promo['hora_inicio']} às {promo['hora_fim']}"
    if pessoas and pessoas < (promo["pessoas_min"] or 1):
        return False, f"exige no mínimo {promo['pessoas_min']} pessoas"
    return True, ""


def situacao_da_promocao(promo, agora):
    """Para o painel: "valendo agora", "agendada (...)", "desativada", "encerrada" ou "começa em ...".
    Uma promoção ligada mas fora do dia ou do horário aparece como agendada, em vez de sumir."""
    ok, _ = promocao_valida(promo, agora)
    if ok:
        return "valendo agora"
    hoje = agora.date().isoformat()
    if not promo["ativa"]:
        return "desativada"
    if hoje > promo["valido_ate"]:
        return "encerrada"
    if hoje < promo["valido_de"]:
        return f"agendada: começa em {promo['valido_de'][8:10]}/{promo['valido_de'][5:7]}"
    horario = f"das {promo['hora_inicio']} às {promo['hora_fim']}" if promo["hora_inicio"] else "o dia todo"
    if agora.isoweekday() in promo["dias_semana"] and promo["hora_inicio"] and \
            _minutos(agora.strftime("%H:%M")) < _minutos(promo["hora_inicio"]):
        return f"agendada: hoje {horario}"
    dias = ", ".join(DIAS[d - 1] for d in sorted(promo["dias_semana"]))
    return f"agendada: {dias}, {horario}"


# ----------------------------------------------------------------- ferramentas

AVISO_FECHADOS = ("nenhum lugar ABERTO AGORA atende ao pedido; estes atendem, mas estão FECHADOS agora. "
                  "Não diga que não existe: diga que estão fechados, quando abrem (abre) e ofereça reserva onde aceita_reserva for verdadeiro")


class Ferramentas:
    """Um objeto por atendimento: sabe de onde a pessoa parte (restaurante do totem ou bairro no celular),
    que horas são e por qual canal ela está (totem ou celular)."""

    def __init__(self, origem, agora, banco, clima=None, canal="totem", chave_rotas="", chave_gemini=None, com_agente=False):
        self.origem = origem  # um restaurante (totem) ou um ponto do bairro (celular): precisa de nome, lat e lng
        self.canal = canal
        self.chave_rotas = chave_rotas  # OpenRouteService; vazio = estimativa em linha reta
        self.chave_gemini = chave_gemini  # para a busca por semelhança (embeddings); vazio = só palavras-chave
        self.agora = agora
        self.banco = banco
        self.clima = clima  # de clima.py; vai para o prompt do agente
        self.registro = []  # ações gravadas nesta conversa (para mostrar na tela)
        # No celular, quem grava é a pessoa, não o modelo: as funções que gravam só deixam a ação pendente,
        # e ela só vai para o banco quando a pessoa toca em "Confirmar" na tela (confirmar_pendente).
        self.pede_confirmacao = canal == "celular" or com_agente
        self.pendente = None
        # No totem, tudo fica preso ao restaurante do totem: o Voltinha não busca nem recomenda outros lugares.
        self.so_esta_casa = canal == "totem"

    def lista(self):
        """As funções que o modelo pode chamar. No totem, só as da própria casa (sem busca de outros restaurantes)."""
        if self.so_esta_casa:
            return [self.ver_restaurante, self.ver_promocoes, self.entrar_na_fila, self.reservar_mesa, self.horarios_livres, self.ver_reserva,
                    self.fazer_checkin, self.cancelar_reserva, self.sair_da_fila, self.ativar_promocao]
        return [self.buscar_restaurantes, self.buscar_prato, self.ver_restaurante, self.ver_promocoes,
                self.entrar_na_fila, self.reservar_mesa, self.horarios_livres, self.ver_reserva, self.cancelar_reserva, self.sair_da_fila, self.ativar_promocao,
                self.mostrar_no_mapa]

    # ---------- confirmação na tela (o modelo não vê)

    FRASE_DO_CONFIRMAR = {"reservar_mesa": "Deixei a reserva pronta", "entrar_na_fila": "Deixei sua entrada na fila pronta",
                          "cancelar_reserva": "Deixei o cancelamento pronto", "sair_da_fila": "Deixei o cancelamento pronto",
                          "fazer_checkin": "Deixei o check-in pronto", "ativar_promocao": "Deixei o cupom pronto"}

    def _aguardar_confirmacao(self, acao, descricao, **argumentos):
        self.pendente = {"acao": acao, "descricao": descricao, "argumentos": argumentos}
        return {"ok": True, "aguardando_confirmacao": True, "feito": False, "resumo": descricao,
                "mensagem": "Ainda não está feito: só vale quando a pessoa tocar no botão Confirmar da tela. "
                            f"Diga que deixou pronto e que falta o toque: \"{self.FRASE_DO_CONFIRMAR.get(acao, 'Deixei tudo pronto')}, "
                            "é só tocar em Confirmar.\""}

    def confirmar_pendente(self):
        """Roda a ação pendente de verdade. Só a tela chama isto, quando a pessoa toca em Confirmar."""
        pendente, self.pendente = self.pendente, None
        if not pendente:
            return {"erro": "nada para confirmar"}
        self.pede_confirmacao = False
        try:
            return getattr(self, pendente["acao"])(**pendente["argumentos"])
        finally:
            self.pede_confirmacao = True

    # ---------- apoio interno (o modelo não vê)

    def _promocoes(self):
        return CATALOGO["promocoes"] + promocoes_do_copiloto(self.banco)

    def _achar(self, nome_ou_id):
        r = self._achar_no_catalogo(nome_ou_id)
        if self.so_esta_casa and r and r["id"] != self.origem.get("id"):
            return None  # no totem, outro restaurante "não existe" para as funções
        return r

    def _nao_achei(self, restaurante):
        if self.so_esta_casa:
            return f"no totem só há informações de {self.origem['nome']}; outros restaurantes, só no app do iFood"
        return f"não encontrei o restaurante '{restaurante}'" if restaurante else "diga qual restaurante"

    def _achar_no_catalogo(self, nome_ou_id):
        if not nome_ou_id:
            return self.origem if "culinaria" in self.origem else None
        alvo = _normalizar(nome_ou_id)
        for r in CATALOGO["restaurantes"]:
            if alvo in (_normalizar(r["id"]), _normalizar(r["nome"])):
                return r
        for r in CATALOGO["restaurantes"]:
            if alvo in _normalizar(r["nome"]):
                return r
        return None

    def _aberto(self, r):
        dia, agora_min = self.agora.isoweekday(), _minutos(self.agora.strftime("%H:%M"))
        ontem = 7 if dia == 1 else dia - 1
        for h in CATALOGO["horarios"]:
            if h["restaurante_id"] != r["id"]:
                continue
            abre, fecha = _minutos(h["abre"]), _minutos(h["fecha"])
            if h["dia_semana"] == dia and (abre <= agora_min < fecha or (fecha < abre and agora_min >= abre)):
                return True
            if h["dia_semana"] == ontem and fecha < abre and agora_min < fecha:  # passou da meia-noite
                return True
        return False

    def _proxima_abertura(self, r):
        """Ex.: "hoje às 18:30" ou "qua às 11:30" (próximos 7 dias), para quando o lugar está fechado."""
        agora_min = _minutos(self.agora.strftime("%H:%M"))
        for dias in range(8):
            dia = (self.agora.isoweekday() - 1 + dias) % 7 + 1
            aberturas = sorted(h["abre"] for h in CATALOGO["horarios"] if h["restaurante_id"] == r["id"] and h["dia_semana"] == dia
                               and (dias or _minutos(h["abre"]) > agora_min))
            if aberturas:
                return ("hoje" if dias == 0 else "amanhã" if dias == 1 else DIAS[dia - 1]) + f" às {aberturas[0]}"
        return "sem horário cadastrado"

    def _fila_agora(self, r):
        """Grupos aguardando (banco) e espera estimada (histórico + fila real)."""
        try:
            with self.banco.connect() as c:
                grupos = c.execute(text("select count(*) from fila_entradas where restaurante_id = :r and status = 'aguardando'"),
                                   {"r": r["id"]}).scalar()
        except Exception as erro:  # banco fora: estima só pelo histórico (plano B)
            print(f"ERRO ao ler a fila (usando só o histórico): {erro!r}", flush=True)
            grupos = 0
        hist = next((e["espera_media_min"] for e in CATALOGO["espera_historica"]
                     if e["restaurante_id"] == r["id"] and e["dia_semana"] == self.agora.isoweekday()
                     and e["hora"] == self.agora.hour), 0)
        return grupos, max(hist, grupos * 5)

    def _resumo(self, r):
        aberto = self._aberto(r)
        info = {
            "id": r["id"], "nome": r["nome"], "culinaria": r["culinaria"], "bairro": r["bairro"],
            "nota": r["nota"], "gasto_medio": f"em média R$ {r['ticket_medio']:.0f} por pessoa",  # já em linguagem simples: o modelo repete como vem (o prompt não precisa proibir termos)
            "aberto_agora": aberto, "aceita_reserva": r["aceita_reserva"],
            "distancia_m": _distancia_m(self.origem, r),
            "beneficios_hoje": self._beneficios_em_texto(r),
            "comodidades": [COMODIDADES[c] for c in r.get("comodidades") or []],
        }
        if r["id"] in CASHBACK:
            info["cashback_percentual"] = CASHBACK[r["id"]]["percentual"]
        if aberto:
            info["mesas_na_fila"], info["espera_estimada_min"] = self._fila_agora(r)
        else:
            info["abre"] = self._proxima_abertura(r)  # fechado agora: quando abre
        return info

    def _promo_vale_hoje(self, p):
        hoje = self.agora.date().isoformat()
        return p["ativa"] and p["valido_de"] <= hoje <= p["valido_ate"] and self.agora.isoweekday() in p["dias_semana"]

    def _beneficios(self, r):
        """Chaves de BENEFICIOS que o restaurante oferece hoje."""
        chaves = {p["beneficio"] for p in self._promocoes() if p["restaurante_id"] == r["id"] and self._promo_vale_hoje(p)}
        if any(c.startswith("cortesia") for c in chaves):
            chaves.add("cortesia")
        if r["id"] in CASHBACK:
            chaves.add("cashback")
        if r["aceita_reserva"]:
            chaves.add("reserva")
        return chaves

    def _beneficios_em_texto(self, r):
        """Cada benefício de hoje com valor e condição, tirados da base."""
        textos = [detalhe_do_beneficio(p) for p in self._promocoes()
                  if p["restaurante_id"] == r["id"] and self._promo_vale_hoje(p) and p["canal"] != "exclusivo_totem"]
        textos += [detalhe_do_beneficio(p) + " (só no totem do restaurante)" for p in self._promocoes()
                   if p["restaurante_id"] == r["id"] and self._promo_vale_hoje(p) and p["canal"] == "exclusivo_totem"]
        if r["id"] in CASHBACK:
            textos.append(f"Cashback: {CASHBACK[r['id']]['percentual']}% da conta volta como crédito para a próxima visita")
        if r["aceita_reserva"]:
            textos.append("Reservas de mesa")
        return list(dict.fromkeys(textos))

    def _usuario(self, conexao, telefone, nome):
        """Acha o usuário pelo telefone; se não existir, cadastra (o cliente consentiu)."""
        if not _digitos(telefone):
            return None
        for uid, tel in conexao.execute(text("select id, telefone from usuarios")):
            if _digitos(tel) == _digitos(telefone):
                return uid
        uid = "u" + uuid.uuid4().hex[:7]
        conexao.execute(text("insert into usuarios (id, nome, telefone, criado_em, ficticio) values (:id, :n, :t, :d, true)"),
                        {"id": uid, "n": nome, "t": telefone, "d": self.agora.date().isoformat()})
        return uid

    def _giftback(self, conexao, usuario_id, restaurante_id):
        if not usuario_id:
            return 0
        saldo = conexao.execute(text("select coalesce(sum(valor), 0) from giftback_carteira where usuario_id = :u "
                                     "and restaurante_id = :r and status = 'disponivel' and expira_em >= :hoje"),
                                {"u": usuario_id, "r": restaurante_id, "hoje": self.agora.date().isoformat()}).scalar()
        return round(float(saldo), 2)

    # ---------- o que o modelo pode chamar

    def buscar_restaurantes(self, culinaria: Culinaria = QUALQUER, bairro: Bairro = QUALQUER, preco_maximo: int = 4,
                            apenas_abertos: bool = True, comodidades: list[Comodidade] = [],
                            ambiente: list[Ambiente] = [], pedido: str = "",
                            beneficio: Beneficio = QUALQUER, modo: Modo = "a_pe", tempo_maximo_min: int = 0) -> list:
        """Busca restaurantes do iFood Comer Fora. Use para recomendar lugares por culinária, bairro, preço, benefício,
        comodidade ou ambiente. Para um prato ou ingrediente específico, use buscar_prato.

        Args:
            culinaria: tipo de comida, ex.: Baiana, Nordestina, Japonesa, Pizzaria. "qualquer" = todas. Para um prato específico, use buscar_prato.
            bairro: bairro de São Paulo, ex.: Pinheiros. "qualquer" = todos (ordenados pela distância de onde a pessoa está).
            preco_maximo: faixa de preço máxima, de 1 (mais barato) a 4 (mais caro). "No precinho" = 1 ou 2.
            apenas_abertos: True para mostrar só os que estão abertos agora.
            comodidades: o que o lugar precisa ter (todas): estacionamento_gratuito, estacionamento_pago, acessibilidade,
                familiar, cadeirinha_infantil, espaco_kids, wifi, aceita_vr, area_externa, pet_friendly, musica_ao_vivo.
                Lista vazia = sem filtro.
            ambiente: tranquilo, animado, intimista, bom_para_trabalhar, bom_para_grupos ou rapido. Os lugares com
                mais desses vêm primeiro (não corta). Lista vazia = sem preferência.
            pedido: o ambiente ou a ocasião com as palavras da pessoa, ex.: "tranquilo para trabalhar", "romântico",
                "animado para grupo". Desempata pelos mais parecidos (não corta). Vazio = ordena pela distância.
            beneficio: só restaurantes com este benefício HOJE: cashback, reserva (aceita reserva de mesa), leve_2_pague_1,
                cortesia (qualquer cortesia), cortesia_doce, cortesia_entrada, cortesia_bebida, desconto_no_local, junte_selos.
                "qualquer" = todos.
            modo: a_pe, carro ou bicicleta, para calcular o tempo até cada restaurante.
            tempo_maximo_min: só restaurantes a até tantos minutos no modo escolhido. 0 = sem limite.
        """
        # A lista fechada orienta o modelo; o código confere de novo, porque nada obriga quem chama a respeitá-la.
        if modo not in Modo.__args__:
            return [{"erro": "modo deve ser a_pe, carro ou bicicleta"}]
        culinaria, e1 = _opcao(culinaria, Culinaria, "culinaria")
        bairro, e2 = _opcao(bairro, Bairro, "bairro")
        if isinstance(comodidades, str):
            comodidades = [comodidades]
        comodidades = [c for c in comodidades or [] if c != QUALQUER]
        e3 = next((f"comodidade '{c}' não existe. Opções: {', '.join(COMODIDADES)}" for c in comodidades if c not in COMODIDADES), None)
        beneficio, e4 = _opcao(beneficio, Beneficio, "beneficio")
        if isinstance(ambiente, str):
            ambiente = [ambiente]
        ambiente = [a for a in ambiente or [] if a in Ambiente.__args__]
        if e1 or e2 or e3 or e4:
            return [{"erro": e1 or e2 or e3 or e4}]
        achados = []
        for r in CATALOGO["restaurantes"]:
            if culinaria and _normalizar(culinaria) not in _normalizar(r["culinaria"] + " " + r["descricao"]):
                continue
            if bairro and _normalizar(bairro) not in _normalizar(r["bairro"]):
                continue
            if r["faixa_preco"] > preco_maximo:
                continue
            if not set(comodidades) <= set(r.get("comodidades") or []):  # filtro exato: precisa ter todas
                continue
            if beneficio and beneficio not in self._beneficios(r):
                continue
            if apenas_abertos and not self._aberto(r):
                continue
            achados.append(r)
        minutos, fonte = self._tempos(modo)
        if tempo_maximo_min:
            achados = [r for r in achados if minutos[r["id"]] <= tempo_maximo_min]
        achados.sort(key=lambda r: (minutos[r["id"]], -r["nota"]))
        # O pedido livre ("tranquilo para trabalhar") ordena por semelhança com o "sobre" de cada casa; não corta ninguém.
        notas = semantica.notas(agente.cliente_gemini(self.chave_gemini), pedido,
                                [semantica.RESTAURANTES.get(r["id"]) for r in achados]) if self.chave_gemini and pedido and achados else None
        if notas:  # as notas dos lugares ficam próximas (0,65 a 0,73): só 0,0005 por minuto, para a distância só desempatar
            pontos = {r["id"]: n - 0.0005 * minutos[r["id"]] for n, r in zip(notas, achados)}
            achados.sort(key=lambda r: -pontos[r["id"]])
        elif pedido:  # sem API: palavras do pedido que aparecem no "sobre" e na descrição
            palavras = [w for w in _normalizar(pedido).split() if len(w) > 3]
            achados.sort(key=lambda r: -sum(w in _normalizar(r["descricao"] + " " + (r.get("sobre") or "")) for w in palavras))
        # O ambiente da lista fechada vem antes da semelhança: embeddings confundem "tranquilo" com "animado".
        achados.sort(key=lambda r: -len(set(ambiente) & set(r.get("ambiente") or [])))  # sort estável: mantém o resto da ordem
        if not achados and apenas_abertos:  # nada aberto: mostra quem atende, fechado agora, e quando abre
            fechados = self.buscar_restaurantes(culinaria or QUALQUER, bairro or QUALQUER, preco_maximo, False, comodidades,
                                                ambiente, pedido, beneficio or QUALQUER, modo, tempo_maximo_min)
            if fechados and "nome" in fechados[0]:
                return [{"aviso": AVISO_FECHADOS}] + fechados
        return [{**self._resumo(r), "sobre": r.get("sobre") or "", "ambiente": r.get("ambiente") or [], "tempo_min": minutos[r["id"]], "modo": modo,
                 "fonte_do_tempo": fonte} | ({"ordem": "semelhança com o pedido" if notas else "palavras do pedido"} if pedido else {})
                for r in achados[:5]] or [{"aviso": "nenhum restaurante encontrado com esses filtros"}]

    def _tempos(self, modo):
        """{restaurante_id: minutos} de onde a pessoa está, no modo pedido (OpenRouteService ou estimativa)."""
        return rotas.tempos(self.origem, CATALOGO["restaurantes"], modo, self.chave_rotas)

    def buscar_prato(self, termos: list[str], tag: Tag = QUALQUER, apenas_abertos: bool = True,
                     modo: Modo = "a_pe", tempo_maximo_min: int = 0) -> list:
        """Procura pratos nos cardápios de TODOS os restaurantes (inclui cardápios enviados por foto), pelo nome,
        descrição, ingredientes e tags. Use quando a pessoa pedir um prato ou ingrediente: "onde tem acarajé?",
        "algo com camarão", "prato sem lactose", "tem prato vegano?".

        Args:
            termos: prato ou ingrediente e seus sinônimos, ex.: ["camarão", "camarões"], ["acarajé"], ["moqueca"].
                Basta um termo bater. Lista vazia = só pela tag.
            tag: dieta (vegetariano, vegano, sem_gluten, sem_lactose) ou estilo (leve, refrescante, picante, gelado,
                reforcado, doce, para_dividir). "qualquer" = sem filtro.
            apenas_abertos: True para mostrar só restaurantes abertos agora.
            modo: a_pe, carro ou bicicleta, para calcular o tempo até cada restaurante.
            tempo_maximo_min: só restaurantes a até tantos minutos no modo escolhido. 0 = sem limite.
        """
        tag, erro = _opcao(tag, Tag, "tag")
        if erro or modo not in Modo.__args__:
            return [{"erro": erro or "modo deve ser a_pe, carro ou bicicleta"}]
        if isinstance(termos, str):
            termos = [termos]
        buscas = [[w.rstrip("s") for w in _normalizar(t).split() if len(w) > 2] for t in termos or []]
        buscas = [b for b in buscas if b]
        if not buscas and not tag:
            return [{"erro": "diga o prato, o ingrediente ou a tag"}]

        def termos_que_batem(p):
            texto = _normalizar(" ".join([p["nome"], p.get("descricao") or ""] + list(p.get("ingredientes") or [])
                                         + list(p["tags"]))).replace(",", " ").replace("_", " ").split()
            # um termo bate se cada palavra dele começa uma palavra do prato ("moqueca" acha "Moqueca baiana", não "abóbora")
            return sum(all(any(t.startswith(w) for t in texto) for w in busca) for busca in buscas)

        def bate(p):
            return (not buscas or termos_que_batem(p) > 0) and (not tag or tag in p["tags"])

        # 1. Filtros exatos cortam: aberto, tempo, tag.
        candidatos, cardapios = [], todos_os_pratos(self.banco)
        minutos, fonte = self._tempos(modo)
        for r in CATALOGO["restaurantes"]:
            if apenas_abertos and not self._aberto(r):
                continue
            if tempo_maximo_min and minutos[r["id"]] > tempo_maximo_min:
                continue
            candidatos += [(r, p) for p in cardapios.get(r["id"], []) if not tag or tag in p["tags"]]
        # 2. A semelhança ordena (embeddings); a palavra exata ganha um bônus. Sem API, só as palavras-chave.
        notas = semantica.notas(agente.cliente_gemini(self.chave_gemini), ", ".join(termos or []) + (f", {tag}" if tag else ""),
                                [semantica.vetor_do_prato(p) for _, p in candidatos]) if self.chave_gemini and termos else None
        if notas:
            # bônus de 0,05 por termo que aparece escrito no prato; perder 0,002 por minuto de caminho desempata pelo mais perto
            pontos = [n + 0.05 * termos_que_batem(p) - 0.002 * minutos[r["id"]] for n, (r, p) in zip(notas, candidatos)]
            corte = max(pontos, default=0) - 0.06  # fica só o que está perto do melhor resultado
            ordem = sorted([(pt, r, p) for pt, (r, p) in zip(pontos, candidatos) if pt >= corte], key=lambda a: -a[0])
        else:
            ordem = sorted([(-minutos[r["id"]], r, p) for r, p in candidatos if bate(p)], key=lambda a: -a[0])
        por_lugar, achados = {}, []
        for _, r, p in ordem:  # até 2 pratos por restaurante, 6 no total
            por_lugar[r["id"]] = por_lugar.get(r["id"], 0) + 1
            if por_lugar[r["id"]] <= 2 and len(achados) < 6:
                achados.append((r, p))
        if not achados and apenas_abertos:  # nada aberto: mostra quem tem, fechado agora, e quando abre
            fechados = self.buscar_prato(termos, tag, False, modo, tempo_maximo_min)
            if fechados and "prato" in fechados[0]:
                return [{"aviso": AVISO_FECHADOS}] + fechados
        return [{"restaurante": r["nome"], "prato": p["nome"], "preco_reais": round(float(p["preco"]), 2),
                 "descricao": p.get("descricao") or "", "ingredientes": p.get("ingredientes") or [], "tags": p["tags"],
                 "calorias_estimadas_kcal": p.get("calorias_estimadas"), "culinaria": r["culinaria"], "bairro": r["bairro"],
                 "distancia_m": _distancia_m(self.origem, r), "tempo_min": minutos[r["id"]], "modo": modo,
                 "fonte_do_tempo": fonte, "busca": "semelhança" if notas else "palavra-chave",
                 "aberto_agora": self._aberto(r), "aceita_reserva": r["aceita_reserva"]}
                | ({} if self._aberto(r) else {"abre": self._proxima_abertura(r)})
                for r, p in achados] or [{"aviso": f"nenhum restaurante {'aberto ' if apenas_abertos else ''}tem isso no cardápio"}]

    def ver_restaurante(self, restaurante: str = "") -> dict:
        """Detalhes de um restaurante: cardápio em destaque, horários, endereço, rota (a pé até 2 km, senão transporte público) a partir de onde a pessoa está,
        espera na fila agora e Cashback (o programa de Giftback do restaurante).

        Args:
            restaurante: nome ou id do restaurante. Vazio = o restaurante onde a pessoa está, se ela estiver num totem.
        """
        r = self._achar(restaurante)
        if not r:
            return {"erro": self._nao_achei(restaurante)}
        info = self._resumo(r)
        info.update({
            "descricao": r["descricao"], "sobre": r.get("sobre") or "", "endereco": f"{r['endereco']} - {r['bairro']}, São Paulo",
            "metro": f"{r['metro_proximo']}, {r['metro_caminhada_min']} min a pé",
            "pagamentos": r["pagamentos"],
            "horarios": [f"{DIAS[h['dia_semana'] - 1]} {h['abre']}-{h['fecha']}" for h in CATALOGO["horarios"] if h["restaurante_id"] == r["id"]],
            # Cardápio completo como está na base: o agente não precisa (nem pode) completar com conhecimento geral.
            "pratos": [{"nome": p["nome"], "preco_reais": round(float(p["preco"]), 2), "descricao": p.get("descricao") or "",
                        "ingredientes": list(p.get("ingredientes") or []), "tags": list(p["tags"]),
                        "calorias_estimadas_kcal": p.get("calorias_estimadas")}
                       for p in pratos_do_restaurante(self.banco, r["id"])],
        })
        if r["id"] != self.origem.get("id"):
            dist = _distancia_m(self.origem, r)
            a_pe = dist <= 2000  # até 2 km, a pé; mais longe, transporte público
            info["rota"] = {
                "distancia_m": dist, "como": "a pé" if a_pe else "metrô/ônibus",
                "tempo_a_pe_min": round(dist * 1.3 / 80) if a_pe else None,  # 80 m/min, +30% pelas ruas
                "link_mapa": f"https://www.google.com/maps/dir/?api=1&origin={self.origem['lat']},{self.origem['lng']}"
                             f"&destination={r['lat']},{r['lng']}&travelmode={'walking' if a_pe else 'transit'}",
            }
        gb = CASHBACK.get(r["id"])
        if gb:
            info["cashback"] = f"{gb['percentual']}% da conta volta como crédito por {gb['validade_dias']} dias. {gb['regras']}"
        if not r["aceita_reserva"]:
            info["reserva"] = "não aceita reserva: só fila (pode entrar na fila remota pelo celular) ou chegar direto"
        return info

    def ver_promocoes(self, restaurante: str = "", pessoas: int = 0, codigo: str = "") -> list:
        """Promoções válidas AGORA. Só ofereça ao cliente o que esta função devolver como válido.

        Args:
            restaurante: nome ou id. Vazio = o restaurante onde a pessoa está, se ela estiver num totem.
            pessoas: tamanho do grupo, se o cliente disse (0 = não sabe).
            codigo: código de cupom que o cliente digitou ou mencionou, ex.: CFBLACK30. Se informado, verifica só esse.
        """
        pessoas, erro = numero_de_pessoas(pessoas, permitir_zero=True)
        if erro:
            return [{"erro": erro}]
        if codigo:
            promos = [p for p in self._promocoes() if p["codigo"].upper() == codigo.strip().upper()
                      and (not self.so_esta_casa or p["restaurante_id"] == self.origem["id"])]
            if not promos:
                return [{"codigo": codigo, "valida": False, "motivo": "código não existe"}]
        else:
            r = self._achar(restaurante)
            if not r:
                return [{"erro": self._nao_achei(restaurante)}]
            promos = [p for p in self._promocoes() if p["restaurante_id"] == r["id"]]
        saida = []
        for p in promos:
            ok, motivo = promocao_valida(p, self.agora, pessoas)
            if ok or codigo:
                saida.append({"codigo": p["codigo"], "restaurante": RESTAURANTES[p["restaurante_id"]]["nome"],
                              "titulo": p["titulo"], "beneficio": detalhe_do_beneficio(p), "regras": p["regras"],
                              "produtos_selecionados": p.get("itens") or [], "consumo_minimo_reais": float(p.get("conta_minima") or 0),
                              "exclusiva_do_totem": p["canal"] == "exclusivo_totem", "valida": ok, "motivo": motivo})
        return saida or [{"aviso": "nenhuma promoção válida agora"}]

    def entrar_na_fila(self, nome: str, pessoas: int, telefone: str = "", restaurante: str = "") -> dict:
        """Coloca o cliente na fila de espera. GRAVA no banco. Só chame depois de o cliente confirmar nome e pessoas.

        Args:
            nome: nome para chamar a mesa (até 30 caracteres).
            pessoas: número de pessoas que a pessoa disse (1 a 10). Nunca suponha.
            telefone: opcional; só com autorização do cliente, para avisar quando a mesa estiver pronta.
            restaurante: nome ou id. Vazio = o restaurante onde a pessoa está, se ela estiver num totem.
        """
        r = self._achar(restaurante)
        if not r:
            return {"erro": self._nao_achei(restaurante)}
        nome, erro_nome = nome_para_chamar(nome)
        if erro_nome:
            return {"erro": erro_nome}
        pessoas, erro = numero_de_pessoas(pessoas)
        telefone, erro_tel = celular(telefone)
        if erro or erro_tel:
            return {"erro": erro or erro_tel}
        if getattr(self, "falas", None) is not None and not pessoas_foram_ditas(self.falas):
            return {"erro": "a pessoa ainda não disse quantas pessoas são: pergunte antes, não suponha"}
        if not self._aberto(r):
            return {"erro": f"{r['nome']} está fechado agora"}
        grupos, espera = self._fila_agora(r)
        if self.pede_confirmacao:
            return self._aguardar_confirmacao(
                "entrar_na_fila", f"Entrar na fila de {r['nome']}: {nome}, {int(pessoas)} pessoas. {texto_da_espera(grupos + 1, espera)}"
                + (", com aviso no telefone" if telefone else ""),
                nome=nome, pessoas=int(pessoas), telefone=telefone, restaurante=r["id"])
        with self.banco.begin() as c:
            uid = self._usuario(c, telefone, nome)
            # Senha curta e legível (C = celular, T = totem, número do dia nesta casa); o id interno continua único.
            letra = "C" if self.canal == "celular" else "T"
            inicio_do_dia = self.agora.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
            numero = c.execute(text("select count(*) from fila_entradas where restaurante_id = :r and id like :prefixo "
                                    "and criado_em >= :inicio"),
                               {"r": r["id"], "prefixo": f"f{letra}%-%", "inicio": inicio_do_dia}).scalar() + 1
            senha = f"{letra}{numero}"
            fid = f"f{senha}-{uuid.uuid4().hex[:6]}"
            c.execute(text("insert into fila_entradas (id, restaurante_id, usuario_id, nome_chamada, pessoas, telefone, "
                           "status, criado_em, espera_estimada_min, origem) values (:id, :r, :u, :n, :p, :t, 'aguardando', :c, :e, :canal)"),
                      {"id": fid, "r": r["id"], "u": uid, "n": nome, "p": int(pessoas), "t": telefone or None,
                       "c": self.agora.isoformat(), "e": espera, "canal": self.canal})
            saldo = self._giftback(c, uid, r["id"])
        self.registro.append(f"Fila: {nome} ({pessoas}p) em {r['nome']}")
        extras = [p for p in self.ver_promocoes(r["id"], int(pessoas)) if p.get("exclusiva_do_totem")]
        return {"ok": True, "senha": senha, "id": fid, "restaurante": r["nome"], "posicao": grupos + 1,
                "espera_estimada_min": espera, "situacao": texto_da_espera(grupos + 1, espera),
                "aviso_por_sms": bool(telefone), "giftback_disponivel_reais": saldo,
                "promocoes_exclusivas_do_totem": extras}

    # ---------- botões do totem (o modelo não vê)

    def mesa_livre_agora(self):
        """Totem: há mesa livre quando ninguém espera na fila e o histórico desta hora não tem espera (até 5 min)."""
        r = self.origem
        if "culinaria" not in r or not self._aberto(r):
            return False
        mesas, espera = self._fila_agora(r)
        return mesas == 0 and espera <= 5

    def sentar_agora(self, nome, pessoas, telefone="", lugar="salão"):
        """Totem com mesa livre: registra a chegada já como sentada (o painel vê quem chegou; o telefone vale para
        Cashback e cupons, como na fila). Usa a mesma validação da fila."""
        res = self.entrar_na_fila(nome, pessoas, telefone)
        if res.get("ok"):
            with self.banco.begin() as c:
                c.execute(text("update fila_entradas set status = 'sentado', espera_estimada_min = 0 where id = :id"),
                          {"id": res["id"]})
            self.registro[-1] = f"Mesa livre: {nome} ({pessoas}p), {lugar}"
            res.update({"lugar": lugar, "posicao": 0, "espera_estimada_min": 0})
        return res

    def reservar_mesa(self, nome: str, pessoas: int, data: str, hora: str, telefone: str = "", restaurante: str = "") -> dict:
        """Reserva mesa. GRAVA no banco. Só chame depois de o cliente confirmar todos os dados.
        Se o horário não tiver mesa, devolve horários livres próximos para oferecer.

        Args:
            nome: nome da reserva (até 30 caracteres).
            pessoas: número de pessoas (1 a 10; de 7 a 10, o restaurante junta duas mesas).
            data: dia da reserva no formato AAAA-MM-DD, ex.: 2026-12-03.
            hora: horário no formato HH:MM (24 h), ex.: 20:00.
            telefone: opcional; celular com DDD, ex.: (11) 91234-5678. Só com autorização do cliente.
            restaurante: nome ou id. Vazio = o restaurante onde a pessoa está, se ela estiver num totem.
        """
        r = self._achar(restaurante)
        if not r:
            return {"erro": self._nao_achei(restaurante)}
        if not r["aceita_reserva"]:
            return {"erro": f"{r['nome']} não aceita reserva; ofereça a fila"}
        nome, erro_nome = nome_para_chamar(nome)
        if erro_nome:
            return {"erro": erro_nome}
        pessoas, erro = numero_de_pessoas(pessoas)
        telefone, erro_tel = celular(telefone)
        if erro or erro_tel:
            return {"erro": erro or erro_tel}
        falas = getattr(self, "falas", None)
        if falas is not None and not pessoas_foram_ditas(falas):
            return {"erro": "a pessoa ainda não disse quantas pessoas são: pergunte antes, não suponha"}
        # A hora também é da pessoa: ou ela disse, ou escolheu entre horários livres que você ofereceu antes da última fala dela.
        oferecidos, oferecidos_em = getattr(self, "horarios_oferecidos", ([], 0))
        escolheu_oferecido = hora in oferecidos and falas is not None and len(falas) > oferecidos_em
        if falas is not None and not escolheu_oferecido and hora not in horas_ditas(falas):
            if not horario_foi_dito(falas):
                return {"erro": "a pessoa ainda não disse o horário: pergunte que horas ela quer, não escolha por ela"}
            return {"erro": f"a pessoa não pediu {hora}: use o horário que ela disse; se ela quer saber os livres, use horarios_livres"}
        # O dia também: "às 20h" sozinho não diz se é hoje ou outro dia.
        if falas is not None:
            ditos = dias_ditos(falas, self.agora)
            if not ditos:
                return {"erro": "a pessoa ainda não disse o dia: pergunte se é para hoje ou outro dia, não suponha"}
            if data not in ditos:
                return {"erro": f"a pessoa falou de {', '.join(f'{d[8:10]}/{d[5:7]}' for d in sorted(ditos))}, não de "
                                f"{data[8:10]}/{data[5:7]}: use o dia que ela disse ou pergunte"}
        # Horário que já passou não se reserva (conta a data e a hora de agora, não a do começo da conversa)
        agora_txt = self.agora.strftime("%Y-%m-%d %H:%M")
        if f"{data} {hora}" <= agora_txt:
            return {"erro": f"{data[8:10]}/{data[5:7]} às {hora} já passou (agora é {self.agora.strftime('%d/%m %H:%M')}): "
                            "diga isso e pergunte outro horário ou outro dia"}

        def livres(slot):
            return self._mesas_livres(slot, pessoas)

        slots = [s for s in CATALOGO["reserva_slots"] if s["restaurante_id"] == r["id"] and s["data"] == data]
        slot = next((s for s in slots if s["hora"] == hora), None)
        if not slot or livres(slot) <= 0:
            alternativas = [s["hora"] for s in slots if f"{data} {s['hora']}" > agora_txt and livres(s) > 0]  # só os que não passaram
            self.horarios_oferecidos = (alternativas[:8], len(getattr(self, "falas", None) or []))
            return {"ok": False, "motivo": "sem mesa nesse horário" if slot else "horário fora da agenda de reservas",
                    "horarios_livres_neste_dia": alternativas[:8]}
        if self.pede_confirmacao:
            return self._aguardar_confirmacao(
                "reservar_mesa", f"Reservar mesa em {r['nome']}: {nome}, {pessoas} pessoas, {data[8:10]}/{data[5:7]} às {hora}",
                nome=nome, pessoas=pessoas, data=data, hora=hora, telefone=telefone, restaurante=r["id"])
        codigo = "RES-" + uuid.uuid4().hex[:4].upper()
        with self.banco.begin() as c:
            uid = self._usuario(c, telefone, nome)
            c.execute(text("insert into reservas (id, restaurante_id, slot_id, usuario_id, pessoas, status, codigo, criado_em, origem) "
                           "values (:id, :r, :s, :u, :p, 'confirmada', :cod, :c, :canal)"),
                      {"id": "rv" + uuid.uuid4().hex[:6], "r": r["id"], "s": slot["id"], "u": uid, "p": pessoas,
                       "cod": codigo, "c": self.agora.isoformat(), "canal": self.canal})
        self.registro.append(f"Reserva: {nome} ({pessoas}p) em {r['nome']}, {data} {hora}")
        return {"ok": True, "codigo": codigo, "restaurante": r["nome"], "data": data, "hora": hora, "pessoas": pessoas}

    def horarios_livres(self, data: str, pessoas: int = 2, restaurante: str = "") -> dict:
        """Horários com mesa livre para reservar num dia. Use quando a pessoa perguntar que horários estão disponíveis.
        Só lê, não reserva nada.

        Args:
            data: dia no formato AAAA-MM-DD, ex.: 2026-12-03.
            pessoas: número de pessoas (1 a 10). Se ainda não souber, use 2.
            restaurante: nome ou id. Vazio = o restaurante onde a pessoa está, se ela estiver num totem.
        """
        r = self._achar(restaurante)
        if not r:
            return {"erro": self._nao_achei(restaurante)}
        if not r["aceita_reserva"]:
            return {"erro": f"{r['nome']} não aceita reserva; ofereça a fila"}
        pessoas, erro = numero_de_pessoas(pessoas)
        if erro:
            return {"erro": erro}
        agora_txt = self.agora.strftime("%Y-%m-%d %H:%M")
        slots = [s for s in CATALOGO["reserva_slots"] if s["restaurante_id"] == r["id"] and s["data"] == data
                 and f"{data} {s['hora']}" > agora_txt]
        livres = [s["hora"] for s in slots if self._mesas_livres(s, pessoas) > 0]
        self.horarios_oferecidos = (livres, len(getattr(self, "falas", None) or []))  # a pessoa pode escolher um destes
        return {"restaurante": r["nome"], "data": data, "pessoas": pessoas, "horarios_livres": livres,
                "aviso": "" if livres else "nenhum horário livre nesse dia; ofereça outro dia ou a fila"}

    def _mesas_livres(self, slot, pessoas):
        """Mesas que sobram num horário para esse tamanho de grupo (de 7 a 10 pessoas, junta uma mesa de 6 com uma de 4)."""
        def mesas(p):
            return [2] if p <= 2 else [4] if p <= 4 else [6] if p <= 6 else [6, 4]
        with self.banco.connect() as c:
            usadas = c.execute(text("select pessoas from reservas where slot_id = :s and status in ('confirmada', 'chegou')"),
                               {"s": slot["id"]}).scalars().all()
        ocupadas = [m for p in usadas for m in mesas(p)]
        return min(slot[f"mesas_{m}_livres"] - ocupadas.count(m) for m in mesas(pessoas))

    def ver_reserva(self, codigo: str) -> dict:
        """Consulta uma reserva pelo código que a pessoa informar (ex.: RES-E735). Só lê, não muda nada.
        Devolve restaurante, dia, horário, quantas pessoas e a situação (inclusive se é para hoje, outro dia ou já passou).

        Args:
            codigo: código da reserva como a pessoa disse, ex.: RES-E735.
        """
        codigo, achada, erro = self._achar_reserva(codigo)
        if erro:
            return {"erro": erro}
        r = next((x for x in CATALOGO["restaurantes"] if x["id"] == achada["restaurante_id"]), {"nome": "outro restaurante"})
        data = str(achada["data"])[:10]
        dias = (date.fromisoformat(data) - self.agora.date()).days
        semana = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"][date.fromisoformat(data).weekday()]
        dia = "hoje" if dias == 0 else "amanhã" if dias == 1 else "ontem" if dias == -1 else f"{semana}, {data[8:10]}/{data[5:7]}"
        passou = f"{data} {achada['hora']}" < self.agora.strftime("%Y-%m-%d %H:%M")
        situacao = {"confirmada": "confirmada", "chegou": "a pessoa já fez o check-in", "cancelada": "cancelada"}.get(
            achada["status"], achada["status"])
        resposta = {"codigo": codigo, "restaurante": r["nome"], "dia": dia, "data": data, "hora": achada["hora"],
                    "pessoas": achada["pessoas"], "situacao": situacao, "e_para_hoje": dias == 0,
                    "ja_passou": passou and achada["status"] == "confirmada"}
        if self.so_esta_casa:
            if achada["restaurante_id"] != self.origem.get("id"):
                resposta["aviso"] = f"esta reserva é do {r['nome']}, não deste restaurante; diga só isso, sem recomendar"
            elif dias == 0 and achada["status"] == "confirmada":
                resposta["chegada"] = "se a pessoa já está aqui, ofereça fazer o check-in (fazer_checkin)"
        return resposta

    def fazer_checkin(self, codigo: str) -> dict:
        """Check-in de quem chegou com reserva para hoje neste restaurante (avisa a casa que a pessoa está na porta).
        GRAVA no banco, depois do toque em Confirmar. Use quando a pessoa disser que chegou e tiver o código.

        Args:
            codigo: código da reserva, ex.: RES-E735.
        """
        codigo, achada, erro = self._achar_reserva(codigo)
        if erro:
            return {"erro": erro}
        if achada["restaurante_id"] != self.origem.get("id"):
            return {"erro": "esta reserva é de outro restaurante; o check-in só vale no restaurante da reserva"}
        if str(achada["data"])[:10] != self.agora.date().isoformat():
            return {"erro": "a reserva não é para hoje: diga para quando é (ver_reserva) e ofereça a fila ou uma reserva para hoje"}
        if achada["status"] != "confirmada":
            return {"erro": "check-in já feito" if achada["status"] == "chegou" else f"reserva {achada['status']}: não dá para fazer check-in"}
        if self.pede_confirmacao:
            return self._aguardar_confirmacao(
                "fazer_checkin", f"Check-in da reserva {codigo}: hoje às {achada['hora']}, {achada['pessoas']} pessoas", codigo=codigo)
        res = self.confirmar_chegada(codigo)
        return {**res, "chegada": True} if res.get("ok") else res

    def cancelar_reserva(self, codigo: str, telefone: str = "") -> dict:
        """Cancela uma reserva confirmada que ainda não passou. GRAVA no banco, depois do toque em Confirmar.
        A mesa volta a ficar livre para outras pessoas.

        Args:
            codigo: código da reserva, ex.: RES-E735.
            telefone: celular da reserva, ex.: (11) 91234-5678. Peça só se a função disser que é preciso.
        """
        codigo, achada, erro = self._achar_reserva(codigo)
        if erro:
            return {"erro": erro}
        if self.so_esta_casa and achada["restaurante_id"] != self.origem.get("id"):
            return {"erro": "esta reserva é de outro restaurante; aqui só dá para cancelar reservas desta casa"}
        if achada["status"] != "confirmada":
            return {"erro": "a reserva já teve check-in e não dá mais para cancelar" if achada["status"] == "chegou"
                            else f"a reserva já está {achada['status']}"}
        data = str(achada["data"])[:10]
        if f"{data} {achada['hora']}" <= self.agora.strftime("%Y-%m-%d %H:%M"):
            return {"erro": "o horário da reserva já passou; não dá mais para cancelar"}
        # Só quem fez a reserva cancela: se ela tem telefone, ele precisa bater (no celular, vale o telefone da conta)
        if _digitos(achada["telefone"] or ""):
            conta = getattr(self, "conta", None)
            telefone = telefone or (conta["telefone"] if conta and not self.so_esta_casa else "")
            if not telefone:
                return {"erro": "para cancelar, peça o celular usado na reserva (não repita nenhum número)"}
            telefone, erro_tel = celular(telefone)
            if erro_tel:
                return {"erro": erro_tel}
            if _digitos(telefone) != _digitos(achada["telefone"]):
                return {"erro": "esse celular não é o da reserva; só quem fez a reserva pode cancelar"}
        r = next((x for x in CATALOGO["restaurantes"] if x["id"] == achada["restaurante_id"]), {"nome": "restaurante"})
        if self.pede_confirmacao:
            return self._aguardar_confirmacao(
                "cancelar_reserva", f"Cancelar a reserva {codigo} em {r['nome']}: {data[8:10]}/{data[5:7]} às {achada['hora']}, "
                                    f"{achada['pessoas']} pessoas", codigo=codigo, telefone=telefone)
        with self.banco.begin() as c:
            c.execute(text("update reservas set status = 'cancelada' where upper(codigo) = :cod and status = 'confirmada'"),
                      {"cod": codigo})
        self.registro.append(f"Cancelamento: reserva {codigo}")
        return {"ok": True, "cancelada": True, "codigo": codigo, "restaurante": r["nome"], "data": data, "hora": achada["hora"]}

    def sair_da_fila(self, senha: str, restaurante: str = "", telefone: str = "") -> dict:
        """Tira a pessoa da fila de hoje (cancela a posição). GRAVA no banco, depois do toque em Confirmar.

        Args:
            senha: senha da fila que a pessoa recebeu, ex.: C12 ou T7.
            restaurante: nome ou id. Vazio = o restaurante do totem ou, no celular, o único onde essa senha está na fila hoje.
            telefone: celular usado na fila, ex.: (11) 91234-5678. Peça só se a função disser que é preciso.
        """
        senha = re.sub(r"[^A-Z0-9]", "", str(senha or "").upper())[:6]
        if not re.fullmatch(r"[CT]\d{1,4}", senha):
            return {"erro": "senha inválida: ela tem uma letra C ou T e um número (ex.: C12). Peça para a pessoa conferir"}
        alvo = None
        if restaurante or self.so_esta_casa:
            alvo = self._achar(restaurante)
            if not alvo:
                return {"erro": self._nao_achei(restaurante)}
        inicio_do_dia = self.agora.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        with self.banco.connect() as c:
            linhas = c.execute(text("select id, restaurante_id, pessoas, telefone, status from fila_entradas "
                                    "where id like :prefixo and criado_em >= :inicio and status in ('aguardando', 'chamado')"
                                    + (" and restaurante_id = :r" if alvo else "")),
                               {"prefixo": f"f{senha}-%", "inicio": inicio_do_dia, "r": alvo["id"] if alvo else None}).mappings().all()
        if not linhas:
            return {"erro": f"não achei a senha {senha} na fila de hoje" + (f" do {alvo['nome']}" if alvo else "")
                            + ". Peça para a pessoa conferir a senha" + ("" if alvo else " e o restaurante")}
        conta = getattr(self, "conta", None)
        if len(linhas) > 1 and conta and not self.so_esta_casa:  # no celular, a da própria conta desempata
            linhas = [l for l in linhas if _digitos(l["telefone"] or "") == _digitos(conta["telefone"])] or linhas
        if len(linhas) > 1:
            return {"erro": "essa senha está na fila de mais de um restaurante hoje: pergunte em qual"}
        entrada = linhas[0]
        if _digitos(entrada["telefone"] or ""):  # só quem entrou na fila sai dela (no celular, vale o telefone da conta)
            telefone = telefone or (conta["telefone"] if conta and not self.so_esta_casa else "")
            if not telefone:
                return {"erro": "para sair da fila, peça o celular usado na fila (não repita nenhum número)"}
            telefone, erro_tel = celular(telefone)
            if erro_tel:
                return {"erro": erro_tel}
            if _digitos(telefone) != _digitos(entrada["telefone"]):
                return {"erro": "esse celular não é o da fila; só quem entrou na fila pode sair dela"}
        r = next((x for x in CATALOGO["restaurantes"] if x["id"] == entrada["restaurante_id"]), {"nome": "restaurante"})
        if self.pede_confirmacao:
            return self._aguardar_confirmacao(
                "sair_da_fila", f"Sair da fila do {r['nome']}: senha {senha}, {entrada['pessoas']} pessoas",
                senha=senha, restaurante=entrada["restaurante_id"], telefone=telefone)
        with self.banco.begin() as c:
            c.execute(text("update fila_entradas set status = 'cancelado' where id = :id and status in ('aguardando', 'chamado')"),
                      {"id": entrada["id"]})
        self.registro.append(f"Saiu da fila: {senha} em {r['nome']}")
        return {"ok": True, "saiu_da_fila": True, "senha": senha, "restaurante": r["nome"]}

    def _achar_reserva(self, codigo):
        """(código normalizado, linha da reserva, erro). Aceita "res e735", "E735" ou "RES-E735"."""
        bruto = re.sub(r"[^A-Z0-9]", "", str(codigo or "").upper())[:12]
        codigo = "RES-" + (bruto[3:] if bruto.startswith("RES") else bruto)
        if len(codigo) != 8:
            return codigo, None, "código inválido: ele tem o formato RES- e 4 letras ou números (ex.: RES-E735). Peça para conferir"
        with self.banco.connect() as c:
            achada = c.execute(text("select v.restaurante_id, v.pessoas, v.status, s.data, s.hora, u.telefone from reservas v "
                                    "join reserva_slots s on s.id = v.slot_id left join usuarios u on u.id = v.usuario_id "
                                    "where upper(v.codigo) = :cod"),
                               {"cod": codigo}).mappings().first()
        if not achada:
            return codigo, None, f"não achei reserva com o código {codigo}. Peça para a pessoa conferir o código"
        return codigo, achada, None

    def mostrar_no_mapa(self, restaurantes: list[str] = [], todos: bool = False) -> dict:
        """Muda o mapa que fica acima da conversa no celular. Use quando a pessoa pedir para ver lugares no mapa
        ("mostra todos no mapa", "quero ver esses dois no mapa", "volta para os de perto"). Não grava nada.

        Args:
            restaurantes: nomes dos restaurantes para mostrar só eles (como vieram das outras funções).
            todos: verdadeiro para mostrar todos os restaurantes do Comer Fora na cidade. Sem restaurantes e sem todos,
                o mapa volta aos restaurantes perto da pessoa.
        """
        if todos:
            self.mapa_pedido = {"modo": "todos"}
            return {"ok": True, "mapa_mostra": f"todos os {len(CATALOGO['restaurantes'])} restaurantes do Comer Fora na cidade"}
        achados = [self._achar_no_catalogo(nome) for nome in restaurantes or []]
        ids = list(dict.fromkeys(r["id"] for r in achados if r))
        nao_achados = [nome for nome, r in zip(restaurantes or [], achados) if not r]
        if restaurantes and not ids:
            return {"erro": "nenhum desses restaurantes está na base: " + ", ".join(nao_achados)}
        self.mapa_pedido = {"modo": "alguns", "ids": ids} if ids else {"modo": "perto"}
        resposta = {"ok": True, "mapa_mostra": ", ".join(RESTAURANTES[i]["nome"] for i in ids) if ids
                    else "os restaurantes perto da pessoa"}
        if nao_achados:
            resposta["nao_encontrados"] = nao_achados
        return resposta

    def ativar_promocao(self, codigo: str, telefone: str, nome: str = "", pessoas: int = 0) -> dict:
        """Ativa uma promoção válida e guarda o cupom no telefone do cliente. GRAVA no banco.
        Só chame com autorização do cliente para usar o telefone.

        Args:
            codigo: código da promoção (veio de ver_promocoes).
            telefone: celular do cliente com DDD, ex.: (11) 91234-5678.
            nome: nome do cliente, se ele disse.
            pessoas: tamanho do grupo, se ele disse.
        """
        pessoas, erro = numero_de_pessoas(pessoas, permitir_zero=True)
        telefone, erro_tel = celular(telefone)
        if erro or erro_tel or not telefone:
            return {"erro": erro or erro_tel or "preciso de um telefone (celular com DDD) para guardar o cupom"}
        promo = next((p for p in self._promocoes() if p["codigo"].upper() == codigo.strip().upper()
                      and (not self.so_esta_casa or p["restaurante_id"] == self.origem["id"])), None)
        if not promo:
            return {"erro": "código não existe"}
        ok, motivo = promocao_valida(promo, self.agora, pessoas)
        if not ok:
            return {"ok": False, "motivo": motivo}
        if promo["canal"] == "exclusivo_totem" and self.canal != "totem":
            return {"ok": False, "motivo": "promoção exclusiva do totem: ative no totem, na entrada do restaurante"}
        condicoes = self._condicoes(promo, pessoas)
        if self.pede_confirmacao:
            return self._aguardar_confirmacao(
                "ativar_promocao", f"Ativar {promo['titulo']} e guardar o cupom no telefone. " + " ".join(condicoes),
                codigo=codigo, telefone=telefone, nome=nome, pessoas=pessoas)
        with self.banco.begin() as c:
            uid = self._usuario(c, telefone, nome or "Cliente")
            usos = c.execute(text("select count(*) from promocao_ativacoes where promocao_id = :p and usuario_id = :u"),
                             {"p": promo["id"], "u": uid}).scalar()
            if usos >= promo["limite_por_usuario"]:
                return {"ok": False, "motivo": f"limite de {promo['limite_por_usuario']} usos por pessoa atingido"}
            cupom = f"{promo['codigo']}-{uid.upper()}"
            c.execute(text("insert into promocao_ativacoes (id, promocao_id, usuario_id, status, codigo_cupom, criado_em, expira_em, origem) "
                           "values (:id, :p, :u, 'ativada', :cup, :c, :e, :canal)"),
                      {"id": "at" + uuid.uuid4().hex[:6], "p": promo["id"], "u": uid, "cup": cupom, "canal": self.canal,
                       "c": self.agora.isoformat(), "e": (self.agora + timedelta(days=7)).isoformat()})
        self.registro.append(f"Promoção {promo['codigo']} ativada")
        return {"ok": True, "cupom": cupom, "titulo": promo["titulo"], "regras": promo["regras"], "valido_por_dias": 7,
                "condicoes": condicoes}

    def _condicoes(self, promo, pessoas):
        """O que o cliente precisa saber antes de usar o cupom. O consumo mínimo vale para a conta, que só existe
        no fim da refeição; aqui o código compara com a conta média do grupo e avisa se não deve alcançar."""
        condicoes = []
        minimo = float(promo.get("conta_minima") or 0)
        if minimo:
            condicoes.append(f"Vale só com consumo a partir de R$ {minimo:.0f}, conferido na conta.")
            ticket = RESTAURANTES[promo["restaurante_id"]]["ticket_medio"]
            if pessoas and ticket * int(pessoas) < minimo:
                condicoes.append(f"Atenção: para {int(pessoas)} pessoas, a conta média aqui fica em R$ {ticket * int(pessoas):.0f}, "
                                 f"abaixo do mínimo.")
        if promo.get("itens"):
            condicoes.append("Vale só para produtos selecionados: " + ", ".join(promo["itens"]) + ".")
        return condicoes

    # ---------- só para os botões do totem (o agente do celular não usa)

    def confirmar_chegada(self, codigo_ou_telefone):
        """Cliente chegou com reserva: acha pelo código (RES-XXXX) ou pelo telefone, para hoje, neste restaurante."""
        r, hoje = self.origem, self.agora.date().isoformat()
        with self.banco.begin() as c:
            linhas = c.execute(text("select v.id, v.codigo, v.pessoas, v.status, s.hora, u.nome, u.telefone from reservas v "
                                    "join reserva_slots s on s.id = v.slot_id left join usuarios u on u.id = v.usuario_id "
                                    "where v.restaurante_id = :r and s.data = :hoje"), {"r": r["id"], "hoje": hoje}).mappings().all()
            busca = str(codigo_ou_telefone or "").strip().upper()[:20]
            achada = next((l for l in linhas if l["codigo"] == busca or
                           (_digitos(busca) and _digitos(l["telefone"]) == _digitos(busca))), None)
            if not achada:
                return {"erro": "não achei reserva para hoje com esse código ou telefone. Quer entrar na fila?"}
            c.execute(text("update reservas set status = 'chegou' where id = :id"), {"id": achada["id"]})
        self.registro.append(f"Chegada: reserva {achada['codigo']}")
        return {"ok": True, "codigo": achada["codigo"], "hora": achada["hora"], "pessoas": achada["pessoas"],
                "nome": achada["nome"] or "cliente"}

    def ver_giftback(self, telefone):
        """Saldo de Cashback (Giftback) do cliente neste restaurante e as regras do programa."""
        programa = CASHBACK.get(self.origem["id"])
        telefone, erro = celular(telefone)
        if erro:
            return {"erro": erro}
        with self.banco.connect() as c:
            uid = next((u for u, t in c.execute(text("select id, telefone from usuarios"))
                        if _digitos(telefone) and _digitos(t) == _digitos(telefone)), None)
            saldo = self._giftback(c, uid, self.origem["id"])
        return {"saldo_reais": saldo, "programa": (f"{programa['percentual']}% da conta volta como crédito por "
                                                   f"{programa['validade_dias']} dias. {programa['regras']}") if programa else ""}


def origem_do_bairro(bairro):
    """Ponto de partida de quem usa o celular: o centro dos restaurantes do bairro."""
    lista = [r for r in CATALOGO["restaurantes"] if r["bairro"] == bairro]
    return {"id": None, "nome": f"você ({bairro})", "bairro": bairro,
            "lat": sum(r["lat"] for r in lista) / len(lista), "lng": sum(r["lng"] for r in lista) / len(lista)}


def origem_da_localizacao(lat, lng):
    """Ponto de partida pela localização do navegador (só com permissão da pessoa; não é gravada no banco).
    Arredonda para ~100 m. Devolve None se a pessoa estiver longe da área do piloto (mais de 30 km do restaurante mais perto)."""
    ponto = {"lat": round(float(lat), 3), "lng": round(float(lng), 3)}
    perto = min(CATALOGO["restaurantes"], key=lambda r: _distancia_m(ponto, r))
    if _distancia_m(ponto, perto) > 30_000:
        return None
    return {"id": None, "nome": "você (localização atual)", "bairro": perto["bairro"], **ponto}
