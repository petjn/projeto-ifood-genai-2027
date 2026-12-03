"""Copiloto do restaurante: acha os horários vazios e sugere uma promoção para preenchê-los.

Sem IA, de propósito: tudo aqui é conta e regra, e o dono decide.
1. Lê o histórico de fila e aponta os horários vazios.
2. Monta uma sugestão por regra: o horário mais vazio, começando na abertura do turno, por 1 hora,
   com cortesia do prato mais barato (o dono pode trocar por outro prato ou por desconto).
3. Confere a proposta (horário de funcionamento, desconto máximo, prato existe...).
4. Dono aprova com um clique. Só então a promoção vai para o banco e o totem passa a oferecer.
"""

import json
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import text

from ferramentas import CATALOGO, DIAS, _minutos, pratos_do_restaurante

DESCONTO_MAXIMO = 30


@dataclass
class Proposta:
    titulo: str
    tipo: str            # desconto_percentual | item_cortesia
    valor: int           # % de desconto; 0 se for cortesia
    item_cortesia: str   # nome do prato; vazio se for desconto
    dias_semana: list    # 1=seg ... 7=dom
    hora_inicio: str     # HH:MM
    hora_fim: str
    pessoas_min: int
    validade_dias: int
    justificativa: str


def horarios_vazios(restaurante_id):
    """Horas com no máximo 1/4 do movimento do pico, agrupadas por hora: [{hora, dias, grupos_medios}]."""
    hist = [e for e in CATALOGO["espera_historica"] if e["restaurante_id"] == restaurante_id]
    if not hist:
        return [], 0
    pico = max(e["grupos_na_fila_media"] for e in hist)
    vazios = {}
    for e in hist:
        if e["grupos_na_fila_media"] <= limite_de_vazio(pico):
            vazios.setdefault(e["hora"], []).append(e)
    saida = [{"hora": f"{h:02d}h", "dias": ", ".join(DIAS[e["dia_semana"] - 1] for e in lista),
              "grupos_medios": round(sum(e["grupos_na_fila_media"] for e in lista) / len(lista), 1)}
             for h, lista in sorted(vazios.items())]
    return saida, pico


def limite_de_vazio(pico):
    """Uma hora é "vazia" num dia quando tem até 1/4 das mesas na fila do pico (o dia e hora mais cheios)."""
    return max(1, pico / 4)


def movimento_por_dia_e_hora(restaurante_id):
    """Mesas na fila em média em cada dia e hora (o mesmo dado que a tabela de horários vazios usa), para o mapa de calor."""
    return [{"dia": DIAS[e["dia_semana"] - 1], "ordem_dia": e["dia_semana"], "hora": f"{e['hora']:02d}h",
             "mesas": e["grupos_na_fila_media"]}
            for e in CATALOGO["espera_historica"] if e["restaurante_id"] == restaurante_id]


def _num(valor):
    """2.0 -> '2'; 1.5 -> '1,5' (número como se fala no Brasil)."""
    return f"{valor:g}".replace(".", ",")


def _hhmm(minutos):
    return f"{minutos // 60:02d}:{minutos % 60:02d}"


def pratos(banco, restaurante_id):
    return sorted(pratos_do_restaurante(banco, restaurante_id), key=lambda p: p["preco"])


def sugerir(banco, restaurante_id, hora=None):
    """Sugestão por regra para um horário vazio: o que o dono escolheu (hora, ex.: 18) ou, sem escolha, o mais vazio.
    Devolve None se não houver horário vazio."""
    hist = [e for e in CATALOGO["espera_historica"] if e["restaurante_id"] == restaurante_id]
    if not hist or not pratos(banco, restaurante_id):
        return None
    pico = max(e["grupos_na_fila_media"] for e in hist)
    vazios = [e for e in hist if e["grupos_na_fila_media"] <= limite_de_vazio(pico)]
    if not vazios:
        return None
    if hora not in {e["hora"] for e in vazios}:
        hora = min(vazios, key=lambda e: (e["grupos_na_fila_media"], e["hora"]))["hora"]
    dias, inicio, fim = [], None, None
    for e in sorted(vazios, key=lambda e: e["dia_semana"]):
        if e["hora"] != hora:
            continue
        for t in CATALOGO["horarios"]:  # turno daquele dia que contém essa hora
            abre, fecha = _minutos(t["abre"]), _minutos(t["fecha"]) or 24 * 60
            if t["restaurante_id"] == restaurante_id and t["dia_semana"] == e["dia_semana"] and abre < (hora + 1) * 60 and fecha > hora * 60:
                comeco = max(hora * 60, abre)
                if inicio is None:
                    inicio, fim = comeco, min(comeco + 60, fecha)
                if comeco == inicio and fecha >= fim:
                    dias.append(e["dia_semana"])
    if not dias:
        return None
    media = round(sum(e["grupos_na_fila_media"] for e in vazios if e["hora"] == hora and e["dia_semana"] in dias) / len(dias), 1)
    prato = next(p for p in pratos(banco, restaurante_id) + [None] if p is None or p.get("categoria") != "bebida")
    prato = (prato or pratos(banco, restaurante_id)[0])["nome"]  # o mais barato que não seja bebida
    return Proposta(
        titulo=f"{prato} de cortesia {'no almoço' if hora < 16 else 'no começo da noite'}"[:60],
        tipo="item_cortesia", valor=0, item_cortesia=prato, dias_semana=dias,
        hora_inicio=_hhmm(inicio), hora_fim=_hhmm(fim), pessoas_min=2, validade_dias=14,
        justificativa=f"Às {hora}h há em média {_num(media)} {'mesa' if media <= 1 else 'mesas'} na fila, contra {_num(pico)} no horário de pico.")


def conferir(banco, proposta, restaurante_id):
    """Regras que a IA não pode furar. Devolve a lista de problemas (vazia = pode aprovar)."""
    problemas = []
    if proposta.tipo == "desconto_percentual" and not 5 <= proposta.valor <= DESCONTO_MAXIMO:
        problemas.append(f"desconto de {proposta.valor}% fora do limite de 5% a {DESCONTO_MAXIMO}%")
    if proposta.tipo == "item_cortesia" and proposta.item_cortesia not in [p["nome"] for p in pratos(banco, restaurante_id)]:
        problemas.append(f"o prato '{proposta.item_cortesia}' não está no cardápio")
    if not proposta.dias_semana or any(d not in range(1, 8) for d in proposta.dias_semana):
        problemas.append("dias da semana inválidos")
    if not 7 <= proposta.validade_dias <= 30:
        problemas.append("validade deve ficar entre 7 e 30 dias")
    try:
        inicio, fim = _minutos(proposta.hora_inicio), _minutos(proposta.hora_fim)
    except ValueError:
        return problemas + ["horário em formato inválido"]
    fora = []
    for d in sorted(proposta.dias_semana):
        turnos = [h for h in CATALOGO["horarios"] if h["restaurante_id"] == restaurante_id and h["dia_semana"] == d]
        if not any(_minutos(h["abre"]) <= inicio < fim <= (_minutos(h["fecha"]) or 24 * 60) for h in turnos):
            fora.append(DIAS[d - 1])
    if fora:
        problemas.append(f"{proposta.hora_inicio}-{proposta.hora_fim} fica fora do horário de funcionamento ({', '.join(fora)})")
    return problemas


def regras_em_texto(proposta, tem_totem=True):
    """As regras mostradas ao cliente são montadas pelo código, não pela IA."""
    regras = [f"válida das {proposta.hora_inicio} às {proposta.hora_fim}",
              "dias: " + ", ".join(DIAS[d - 1] for d in sorted(proposta.dias_semana)),
              "ativada somente pelo totem" if tem_totem else "ativada pelo app",
              "não cumulativa com outras promoções", "1 uso por pessoa"]
    if proposta.pessoas_min > 1:
        regras.insert(2, f"mínimo de {proposta.pessoas_min} pessoas na mesa")
    if proposta.tipo == "item_cortesia":
        regras.insert(0, f"cortesia: {proposta.item_cortesia}")
    return regras


def beneficio_da_proposta(banco, proposta, restaurante_id):
    """O tipo de benefício do app (filtro do Comer Fora) que a promoção vai ter."""
    if proposta.tipo == "desconto_percentual":
        return "desconto_no_local"
    categoria = next((p.get("categoria") for p in pratos(banco, restaurante_id) if p["nome"] == proposta.item_cortesia), None)
    return {"sobremesa": "cortesia_doce", "entrada": "cortesia_entrada", "bebida": "cortesia_bebida"}.get(categoria, "cortesia")


def publicar(banco, proposta, restaurante_id, agora, tem_totem=True):
    """Grava a promoção aprovada. A partir daqui, ver_promocoes já a encontra: só no totem, se a casa tem totem;
    no app (Voltinha no celular), se não tem."""
    postgres = banco.dialect.name == "postgresql"
    def lista(v):
        return v if postgres else json.dumps(v, ensure_ascii=False)
    codigo = "CP" + uuid.uuid4().hex[:5].upper()
    with banco.begin() as c:
        c.execute(text("insert into promocoes (id, restaurante_id, tipo, titulo, valor, dias_semana, hora_inicio, hora_fim, "
                       "pessoas_min, conta_minima, canal, valido_de, valido_ate, limite_por_usuario, cumulativa, codigo, regras, ativa, "
                       "beneficio, itens) values (:id, :r, :tipo, :titulo, :valor, :dias, :hi, :hf, :pmin, 0, :canal, :de, :ate, "
                       "1, false, :cod, :regras, true, :ben, :itens)"),
                  {"id": "cp" + uuid.uuid4().hex[:6], "r": restaurante_id, "canal": "exclusivo_totem" if tem_totem else "app_e_totem", "tipo": proposta.tipo, "titulo": proposta.titulo,
                   "valor": proposta.valor, "dias": lista(sorted(proposta.dias_semana)), "hi": proposta.hora_inicio,
                   "hf": proposta.hora_fim, "pmin": max(1, proposta.pessoas_min), "de": agora.date().isoformat(),
                   "ate": (agora + timedelta(days=proposta.validade_dias)).date().isoformat(), "cod": codigo,
                   "regras": lista(regras_em_texto(proposta, tem_totem)), "ben": beneficio_da_proposta(banco, proposta, restaurante_id),
                   "itens": lista([proposta.item_cortesia] if proposta.tipo == "item_cortesia" else [])})
    return codigo


def desativar(banco, promocao_id):
    with banco.begin() as c:
        c.execute(text("update promocoes set ativa = false where id = :id"), {"id": promocao_id})
