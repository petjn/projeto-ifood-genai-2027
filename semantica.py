"""Busca por semelhança (embeddings do Gemini) para pedidos vagos: "algo leve e refrescante" acha um poke ou um ceviche
mesmo sem essas palavras no cardápio, e "lugar tranquilo para trabalhar" acha a padaria com mesas compridas e wi-fi.

- Cada prato vira um vetor (gemini-embedding-001, 256 números) a partir do nome, descrição, ingredientes e tags.
  Os do catálogo ficam em dados/embeddings_pratos.json (gerado uma vez: python semantica.py). Os do cardápio por foto
  são calculados ao salvar e guardados no banco.
- Cada restaurante também vira um vetor, a partir do "sobre" (ambiente), descrição, comodidades e culinária
  (dados/embeddings_restaurantes.json, gerado junto).
- Na busca, o pedido vira um vetor (1 pedido à API, guardado em cache) e os pratos são ordenados pela semelhança.
- Se a API falhar, devolve None e a busca usa só as palavras-chave.
"""

import json
import math
import time
from functools import lru_cache
from pathlib import Path

from google.genai import types

MODELO, DIMENSOES = "gemini-embedding-001", 256
ARQUIVO = Path(__file__).parent / "dados" / "embeddings_pratos.json"
ARQUIVO_RESTAURANTES = ARQUIVO.parent / "embeddings_restaurantes.json"


def _ler(arquivo):
    return json.loads(arquivo.read_text(encoding="utf-8")) if arquivo.exists() else {}


CATALOGO = _ler(ARQUIVO)  # nome do prato -> vetor
RESTAURANTES = _ler(ARQUIVO_RESTAURANTES)  # id do restaurante -> vetor


def texto_do_prato(p):
    return (f"{p['nome']}. {p.get('descricao') or ''}. Ingredientes: {', '.join(p.get('ingredientes') or [])}. "
            f"Tags: {', '.join(p.get('tags') or [])}")


def texto_do_restaurante(r):
    """O ambiente primeiro ("sobre"): é para os pedidos de ambiente/ocasião; culinária e comodidades já têm filtro exato."""
    return (f"Ambiente: {r.get('sobre') or ''} {r['descricao']} Comodidades: "
            f"{', '.join(c.replace('_', ' ') for c in r.get('comodidades') or [])}. Restaurante de culinária {r['culinaria']}.")


def vetores(cliente, textos, tarefa):
    """tarefa: RETRIEVAL_DOCUMENT para pratos, RETRIEVAL_QUERY para o pedido.
    No plano grátis cada texto conta como 1 pedido, até 100 por minuto: vai de 90 em 90, esperando 1 minuto."""
    saida = []
    for i in range(0, len(textos), 90):
        if i:
            time.sleep(61)
        r = cliente.models.embed_content(model=MODELO, contents=textos[i:i + 90], config=types.EmbedContentConfig(
            task_type=tarefa, output_dimensionality=DIMENSOES))
        saida += [[round(v, 5) for v in e.values] for e in r.embeddings]
    return saida


@lru_cache(maxsize=200)
def vetor_do_pedido(cliente, pedido):
    return vetores(cliente, [pedido], "RETRIEVAL_QUERY")[0]


def semelhanca(a, b):
    return sum(x * y for x, y in zip(a, b)) / (math.hypot(*a) * math.hypot(*b) or 1)


def notas(cliente, pedido, lista_de_vetores):
    """[semelhança de 0 a 1 para cada vetor], ou None se não der (sem chave ou API fora). Item sem vetor = 0."""
    try:
        q = vetor_do_pedido(cliente, pedido)
    except Exception:
        return None
    return [semelhanca(q, v) if v else 0 for v in lista_de_vetores]


def vetor_do_prato(p):
    return p.get("embedding") or CATALOGO.get(p["nome"])


if __name__ == "__main__":  # gera os arquivos do catálogo: GEMINI_API_KEY=... python semantica.py [pratos|restaurantes]
    import os
    import sys
    from google import genai
    dados = json.loads((ARQUIVO.parent / "comer_fora.json").read_text(encoding="utf-8"))
    cliente = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    qual = sys.argv[1] if len(sys.argv) > 1 else "tudo"
    if qual in ("pratos", "tudo"):
        unicos = {p["nome"]: p for p in dados["pratos"]}
        vs = vetores(cliente, [texto_do_prato(p) for p in unicos.values()], "RETRIEVAL_DOCUMENT")
        ARQUIVO.write_text(json.dumps(dict(zip(unicos, vs)), ensure_ascii=False), encoding="utf-8")
        print(len(vs), "pratos")
    if qual in ("restaurantes", "tudo"):
        if qual == "tudo":
            time.sleep(61)  # respeita o limite de 100 textos por minuto do plano grátis
        rs = dados["restaurantes"]
        vs = vetores(cliente, [texto_do_restaurante(r) for r in rs], "RETRIEVAL_DOCUMENT")
        ARQUIVO_RESTAURANTES.write_text(json.dumps({r["id"]: v for r, v in zip(rs, vs)}), encoding="utf-8")
        print(len(vs), "restaurantes")
