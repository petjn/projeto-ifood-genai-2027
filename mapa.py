"""Mapa do celular: onde a pessoa está e os restaurantes ao redor. Sem IA e sem chamada extra ao Gemini.

- Mapa: OpenStreetMap (gratuito), desenhado com folium e mostrado com streamlit-folium.
- Pontos: as coordenadas (lat, lng) que já estão na base.
- Filtro: quando a resposta do Voltinha cita restaurantes pelo nome, o mapa mostra só esses (comparação de texto, em código).
- Janela do ícone: as mesmas regras que o Voltinha usa (aberto, benefícios de hoje), então mapa e conversa não se contradizem.
- Banco: 1 leitura por desenho do mapa (promoções do Copiloto), para não pesar no Supabase.
"""

import html
import re

import folium
from streamlit_folium import st_folium

from ferramentas import CATALOGO, _distancia_m, _minutos, _normalizar

RAIO_M = 2500  # sem filtro, mostra o que está a até 2,5 km...
MINIMO = 8  # ...ou, se houver poucos, os 8 mais perto
VERMELHO = "red"  # cor de ícone do folium mais perto do vermelho do iFood


def _so_letras(texto):
    """Sem acento, minúsculo e sem pontuação: 'Brasa & Pão!' -> 'brasa pao'."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", _normalizar(texto)).split())


# Textos de pratos: um apelido que aparece neles (ex.: 'baiao de dois', 'massa madre') confundiria prato com restaurante
TEXTOS_DE_PRATOS = " | ".join(_so_letras(f"{p['nome']} {p.get('descricao') or ''} {' '.join(p.get('ingredientes') or [])}")
                              for p in CATALOGO["pratos"])
PALAVRAS_SOLTAS = {"de", "do", "da", "dos", "das", "e"}
EXPRESSOES_COMUNS = {"massa madre", "brunch casa", "chopperia pe"}  # apelidos que podem aparecer na fala sem ser o restaurante


def _apelidos(nome):
    """O nome inteiro e, nos nomes de 3 palavras ou mais, as 2 e as 3 primeiras palavras
    ('Casa Itapuã Moquecaria' -> 'casa itapua'; 'Panela de Barro da Tia Zélia' -> 'panela de barro'), porque o Voltinha
    às vezes encurta o nome. O apelido é descartado se terminar em 'de', 'do'... ou aparecer no texto de algum prato."""
    completo = _so_letras(nome)
    palavras = completo.split()
    apelidos = [completo]
    for tamanho in (2, 3):
        if len(palavras) > tamanho:
            curto = " ".join(palavras[:tamanho])
            if palavras[tamanho - 1] not in PALAVRAS_SOLTAS and curto not in EXPRESSOES_COMUNS and f" {curto} " not in f" {TEXTOS_DE_PRATOS} ":
                apelidos.append(curto)
    return apelidos


APELIDOS = {r["id"]: _apelidos(r["nome"]) for r in CATALOGO["restaurantes"]}


def citados(texto):
    """Ids dos restaurantes que a resposta do Voltinha cita pelo nome, na ordem da base."""
    alvo = f" {_so_letras(texto)} "
    return [rid for rid, apelidos in APELIDOS.items() if any(f" {a} " in alvo for a in apelidos)]


def restaurantes_do_mapa(origem, destaque):
    """destaque = "todos" (a cidade toda), uma lista de ids (só esses) ou vazio (os de perto: até RAIO_M ou os MINIMO
    mais próximos)."""
    if destaque == "todos":
        return list(CATALOGO["restaurantes"])
    if destaque:
        return [r for r in CATALOGO["restaurantes"] if r["id"] in destaque]
    perto = sorted(CATALOGO["restaurantes"], key=lambda r: _distancia_m(origem, r))
    return [r for i, r in enumerate(perto) if i < MINIMO or _distancia_m(origem, r) <= RAIO_M]


def _turnos(r, dia):
    """Turnos do restaurante num dia da semana (1 = segunda), em ordem: [("11:30", "15:00"), ("18:30", "23:00")]."""
    return sorted((h["abre"], h["fecha"]) for h in CATALOGO["horarios"] if h["restaurante_id"] == r["id"] and h["dia_semana"] == dia)


def _fecha_as(r, agora):
    """Hora em que fecha o turno aberto agora (inclui o turno de ontem que passa da meia-noite). None se não achar."""
    dia, minuto = agora.isoweekday(), _minutos(agora.strftime("%H:%M"))
    ontem = 7 if dia == 1 else dia - 1
    for abre, fecha in _turnos(r, dia):
        a, fe = _minutos(abre), _minutos(fecha)
        if a <= minuto < fe or (fe < a and minuto >= a):
            return fecha
    for abre, fecha in _turnos(r, ontem):
        if _minutos(fecha) < _minutos(abre) and minuto < _minutos(fecha):
            return fecha
    return None


def informacoes(f, r):
    """O que a janela mostra, calculado com as regras do atendimento f (sem ler a fila, que custaria 1 consulta por casa)."""
    aberto = f._aberto(r)
    return {"aberto_agora": aberto, "abre": None if aberto else f._proxima_abertura(r),
            "fecha": _fecha_as(r, f.agora) if aberto else None, "horario_hoje": _turnos(r, f.agora.isoweekday()),
            "gasto_medio": f"em média R$ {r['ticket_medio']:.0f} por pessoa",
            "beneficios_hoje": f._beneficios_em_texto(r), "distancia_m": _distancia_m(f.origem, r)}


def janela(r, info):
    """Conteúdo da janela que abre ao tocar no ícone (HTML escapado: o texto vem da base)."""
    e = html.escape
    if info["aberto_agora"]:
        situacao = "🟢 Aberto agora" + (f" · fecha às {e(info['fecha'])}" if info.get("fecha") else "")
    else:
        situacao = f"🔴 Fechado · abre {e(info.get('abre') or 'em breve')}"
    turnos = info.get("horario_hoje") or []
    hoje = " · ".join(f"{e(a)}–{e(fe)}" for a, fe in turnos) if turnos else "fechado"
    # na janela, só o nome de cada benefício (a condição completa o Voltinha explica na conversa)
    nomes = list(dict.fromkeys(b.split(":")[0].replace("Ganhe ", "") for b in info["beneficios_hoje"]))
    beneficios = " · ".join(e(n) for n in nomes)
    distancia = info["distancia_m"]
    longe = f"{distancia} m" if distancia < 1000 else f"{distancia / 1000:.1f} km".replace(".", ",")
    rota = f"https://www.google.com/maps/search/?api=1&query={r['lat']},{r['lng']}"
    return (f"<div style='font-family:sans-serif;font-size:13px;line-height:1.4;max-height:150px;overflow-y:auto'>"
            f"<b style='font-size:15px'>{e(r['nome'])}</b><br>"
            f"{e(r['culinaria'])} · ⭐ {str(r['nota']).replace('.', ',')} · {longe} daqui<br>"
            f"{e(info['gasto_medio'])}<br>{situacao}<br>🕒 Hoje: {hoje}"
            + (f"<br><b>Benefícios hoje:</b> {beneficios}<br>" if beneficios else "<br>")
            + f"📍 {e(r['endereco'])} - {e(r['bairro'])}<br>"
            f"<a href='{rota}' target='_blank' rel='noopener'>Abrir no mapa</a></div>")


def _enquadrar(pontos):
    """Cantos do mapa com folga: mais em cima, porque o ícone fica acima do ponto e seria cortado na borda.
    (A margem em pixels do Leaflet não chega a valer dentro do streamlit-folium, então a folga vai em graus.)"""
    lats, lngs = [p["lat"] for p in pontos], [p["lng"] for p in pontos]
    dlat, dlng = max(max(lats) - min(lats), 0.003), max(max(lngs) - min(lngs), 0.003)
    return [[min(lats) - dlat * 0.12, min(lngs) - dlng * 0.15], [max(lats) + dlat * 0.3, max(lngs) + dlng * 0.15]]


def mostrar_mapa(f, destaque, chave, altura=230):
    """Desenha o mapa. f é o atendimento (Ferramentas): dá a origem e os dados de cada casa."""
    origem = f.origem
    lista = restaurantes_do_mapa(origem, destaque)
    mapa = folium.Map(location=[origem["lat"], origem["lng"]], zoom_start=15, tiles="OpenStreetMap", control_scale=True)
    folium.Marker([origem["lat"], origem["lng"]], tooltip="Você está aqui",
                  icon=folium.Icon(color="blue", icon="user", prefix="fa")).add_to(mapa)
    promocoes = f._promocoes()  # a única leitura do banco; as casas abaixo usam esta lista
    f._promocoes = lambda: promocoes
    try:
        infos = {r["id"]: informacoes(f, r) for r in lista}
    finally:
        del f._promocoes  # volta ao método normal do atendimento
    for r in lista:
        info = infos[r["id"]]
        folium.Marker([r["lat"], r["lng"]], tooltip=r["nome"],
                      popup=folium.Popup(janela(r, info), max_width=260),
                      icon=folium.Icon(color=VERMELHO if info["aberto_agora"] else "gray", icon="cutlery", prefix="fa")
                      ).add_to(mapa)
    mapa.fit_bounds(_enquadrar([origem] + lista), max_zoom=16)
    # returned_objects=[]: arrastar ou tocar no mapa não recarrega a página nem a conversa
    st_folium(mapa, height=altura, use_container_width=True, returned_objects=[], key=chave)
    return lista
