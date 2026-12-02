"""Clima agora, pela Open-Meteo (grátis, sem chave). Só entra no prompt do agente.
Se a API falhar, devolve None e o agente segue sem clima."""

import json
import time
import urllib.request

URL = ("https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lng}"
       "&current=temperature_2m,precipitation,weather_code&timezone=America%2FSao_Paulo")
_cache = {}           # (lat, lng) -> (hora da consulta, resultado): evita pedir de novo a cada clique


def clima_agora(lat, lng):
    chave = (round(lat, 2), round(lng, 2))
    if chave in _cache and time.time() - _cache[chave][0] < 600:  # 10 minutos
        return _cache[chave][1]
    try:
        with urllib.request.urlopen(URL.format(lat=lat, lng=lng), timeout=3) as resposta:
            atual = json.load(resposta)["current"]
        # Códigos WMO 51 a 99 = garoa, chuva, pancada ou tempestade
        resultado = {"temperatura_c": round(atual["temperature_2m"]),
                     "chovendo": atual["precipitation"] > 0 or 51 <= atual["weather_code"] <= 99}
    except Exception:
        resultado = None
    _cache[chave] = (time.time(), resultado)
    return resultado


def descrever(clima):
    """Texto curto para o prompt do agente e para a tela."""
    if not clima:
        return "sem informação de clima"
    return f"{clima['temperatura_c']} °C, {'chovendo' if clima['chovendo'] else 'sem chuva'}"
