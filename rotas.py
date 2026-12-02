"""Tempo de deslocamento até os restaurantes, pela OpenRouteService (grátis, com chave, sem cartão).

Uma chamada da "matriz" devolve o tempo de UM ponto de partida até TODOS os restaurantes, a pé, de carro
ou de bicicleta. O resultado fica guardado por 1 hora para cada ponto e modo, então cada bairro gasta no
máximo 1 pedido por modo por hora.

Sem chave, ou se a API falhar (limite, rede, tempo esgotado), usa a estimativa em linha reta, que é
aproximada: a resposta diz qual das duas foi usada ("fonte").
A OpenRouteService não tem transporte público; para isso o agente manda o link do Google Maps.
"""

import json
import math
import time
import urllib.request

URL = "https://api.openrouteservice.org/v2/matrix/{perfil}"
PERFIS = {"a_pe": "foot-walking", "carro": "driving-car", "bicicleta": "cycling-regular"}
# Estimativa de reserva: velocidade média em km/h e quanto a rua é mais longa que a linha reta
ESTIMATIVA = {"a_pe": (5, 1.3), "bicicleta": (14, 1.3), "carro": (20, 1.4)}
_cache = {}  # (lat, lng, modo) -> (validade, {restaurante_id: minutos}, fonte)


def _linha_reta_m(a, b):
    lat = math.radians((a["lat"] + b["lat"]) / 2)
    dx = (b["lng"] - a["lng"]) * 111_320 * math.cos(lat)
    dy = (b["lat"] - a["lat"]) * 110_540
    return math.hypot(dx, dy)


def estimativa(origem, restaurantes, modo):
    kmh, fator = ESTIMATIVA[modo]
    return {r["id"]: max(1, round(_linha_reta_m(origem, r) * fator / (kmh * 1000 / 60))) for r in restaurantes}


def tempos(origem, restaurantes, modo, chave_api):
    """{restaurante_id: minutos} e a fonte ("openrouteservice" ou "estimativa em linha reta")."""
    chave_cache = (round(origem["lat"], 4), round(origem["lng"], 4), modo)
    if chave_cache in _cache and time.time() < _cache[chave_cache][0]:
        return _cache[chave_cache][1], _cache[chave_cache][2]
    if chave_api:
        try:
            corpo = {"locations": [[origem["lng"], origem["lat"]]] + [[r["lng"], r["lat"]] for r in restaurantes],
                     "sources": [0], "destinations": list(range(1, len(restaurantes) + 1)), "metrics": ["duration"]}
            pedido = urllib.request.Request(URL.format(perfil=PERFIS[modo]), data=json.dumps(corpo).encode(),
                                            headers={"Authorization": chave_api, "Content-Type": "application/json"})
            with urllib.request.urlopen(pedido, timeout=5) as resposta:
                segundos = json.load(resposta)["durations"][0]
            resultado = estimativa(origem, restaurantes, modo)  # base para algum destino sem rota
            resultado.update({r["id"]: max(1, round(s / 60)) for r, s in zip(restaurantes, segundos) if s is not None})
            _cache[chave_cache] = (time.time() + 3600, resultado, "openrouteservice")  # guarda 1 hora
            return resultado, "openrouteservice"
        except Exception:
            pass  # segue com a estimativa
    resultado = estimativa(origem, restaurantes, modo)
    _cache[chave_cache] = (time.time() + 300, resultado, "estimativa em linha reta")  # tenta a API de novo em 5 min
    return resultado, "estimativa em linha reta"
