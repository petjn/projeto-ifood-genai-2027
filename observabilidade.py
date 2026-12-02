"""Observabilidade do Voltinha com o LangSmith (opcional).

Cada mensagem da pessoa vira um "trace" no LangSmith, em árvore:
    Voltinha (celular|totem)          <- o turno inteiro: pergunta, resposta, funções usadas, tempo total
      ├─ gemini                       <- cada ida ao Gemini: o que foi mandado, o que voltou, tokens, latência
      ├─ buscar_restaurantes          <- cada função chamada: argumentos, resultado ou erro, latência
      └─ gemini                       <- o Gemini de novo, agora com o resultado da função
Metadados em todo turno: tela, conta da demo, restaurante do totem, versão do prompt, modelo e id da conversa
(o LangSmith agrupa os turnos da mesma conversa na aba Threads).

Desligado por padrão: sem LANGSMITH_API_KEY (ou com LANGSMITH_TRACING = "false"), nada é enviado e o app funciona igual.
A chave vem só dos Secrets do Streamlit ou de variável de ambiente, nunca do código.

LGPD: telefones são mascarados ANTES de sair do app, "(11) 9****-**78", em qualquer campo ou texto. O prompt de sistema
não vai para o trace (só a versão), porque leva o telefone da conta. Falhas do LangSmith nunca derrubam o Voltinha.
"""

import os
import re
from contextlib import contextmanager

try:
    from langsmith import Client
    from langsmith.run_helpers import trace, tracing_context
except ImportError:  # sem a biblioteca instalada, o rastreamento só fica desligado
    Client = trace = tracing_context = None

PROJETO_PADRAO = "voltinha-ifood"
_estado = {"ativo": False, "cliente": None, "projeto": PROJETO_PADRAO, "motivo": "ainda não configurado", "erro": None,
           "assinatura": None}


def _erro_ao_enviar(erro):
    """O envio é em segundo plano: sem isto, chave recusada ou endpoint errado não aparecem em lugar nenhum."""
    texto = str(erro)
    if "401" in texto or "403" in texto or "Unauthorized" in texto or "Forbidden" in texto:
        resumo = "o LangSmith recusou a chave (confira LANGSMITH_API_KEY; conta na Europa precisa de LANGSMITH_ENDPOINT)"
    elif "404" in texto:
        resumo = "endereço do LangSmith errado (confira LANGSMITH_ENDPOINT)"
    else:
        resumo = f"falha ao enviar ao LangSmith: {type(erro).__name__}"
    _estado["erro"] = resumo
    print(f"LANGSMITH ERRO AO ENVIAR: {resumo} | {texto[:300]}", flush=True)  # aparece em Manage app > logs


def configurar(ler):
    """Liga o rastreamento se houver chave. `ler(nome, padrao)` busca nos Secrets do Streamlit ou no ambiente.
    Os valores são passados direto ao cliente do LangSmith (não dependem de variável de ambiente)."""
    chave = str(ler("LANGSMITH_API_KEY", "") or "").strip()
    ligado = str(ler("LANGSMITH_TRACING", "true") or "true").strip().lower() not in ("false", "0", "nao", "não", "off")
    projeto = str(ler("LANGSMITH_PROJECT", PROJETO_PADRAO) or PROJETO_PADRAO).strip()
    endpoint = str(ler("LANGSMITH_ENDPOINT", "") or "").strip() or None  # só para conta na região EU
    motivo = (None if Client else "biblioteca langsmith não instalada (confira o requirements.txt e reinicie o app)") \
        or (None if chave else "sem LANGSMITH_API_KEY nos Secrets") or (None if ligado else 'LANGSMITH_TRACING = "false"')
    if motivo:
        if _estado["motivo"] != motivo:
            print(f"LANGSMITH DESLIGADO: {motivo}", flush=True)
        _estado.update(ativo=False, cliente=None, motivo=motivo, assinatura=None)
        return False
    assinatura = (chave, projeto, endpoint)
    if _estado["ativo"] and _estado["assinatura"] == assinatura:  # o Streamlit roda o script a cada clique: cria uma vez só
        return True
    try:
        _estado["cliente"] = Client(api_key=chave, api_url=endpoint, hide_inputs=mascarar, hide_outputs=mascarar,
                                    hide_metadata=mascarar,  # segunda trava: mascara de novo na hora de enviar
                                    tracing_error_callback=_erro_ao_enviar)
        _estado.update(ativo=True, projeto=projeto, motivo=None, erro=None, assinatura=assinatura)
        print(f"LANGSMITH LIGADO: projeto {projeto!r}, endereço {endpoint or 'padrão (EUA)'}", flush=True)
    except Exception as erro:
        _estado.update(ativo=False, cliente=None, motivo=f"erro ao criar o cliente: {erro!r}", assinatura=None)
        print(f"LANGSMITH DESLIGADO: {erro!r}", flush=True)
    return _estado["ativo"]


def situacao():
    """Texto curto para a tela: ligado (e para qual projeto) ou desligado (e por quê)."""
    if _estado["ativo"]:
        return f"🟢 LangSmith ligado · projeto {_estado['projeto']}" + (f" · ⚠️ {_estado['erro']}" if _estado["erro"] else "")
    return f"⚪ LangSmith desligado · {_estado['motivo']}"


def enviar_agora():
    """Empurra os traces pendentes em segundo plano (não atrasa a resposta)."""
    if _estado["ativo"] and _estado["cliente"] is not None:
        import threading
        threading.Thread(target=lambda: _estado["cliente"].flush(timeout=10), daemon=True).start()


def ativo():
    return _estado["ativo"]


# ---------------- Máscara de telefone (LGPD) ----------------

# Formatos de telefone: +55 11 98765-4321, (11) 98765-4321, 11987654321, 11 98765 4321, (11) 3456-7890, 98765-4321.
# As travas nas pontas evitam pegar pedaço de número maior, coordenada (-23.5613456789), data ou preço.
_CANDIDATO = re.compile(r"(?<![\d])(?<!\d[.,])(?:\+?55[ -]?)?(?:\(?\d{2}\)?[ -]?)?9?\d{4}[ -]?\d{4}(?!\d)(?![.,]\d)")


def _mascarar_numero(trecho):
    d = "".join(c for c in trecho if c.isdigit())
    if len(d) in (12, 13) and d.startswith("55"):
        d = d[2:]
    if len(d) == 11 and d[2] == "9":  # celular com DDD
        return f"({d[:2]}) 9****-**{d[-2:]}"
    if len(d) == 10:  # fixo com DDD
        return f"({d[:2]}) ****-**{d[-2:]}"
    if len(d) == 9 and d[0] == "9":  # celular sem DDD
        return f"9****-**{d[-2:]}"
    return trecho  # não é telefone (ex.: data, horário): fica como está


def mascarar(valor, chave=""):
    """Copia o valor com os telefones mascarados (dicionários, listas e textos, em qualquer profundidade)."""
    if isinstance(valor, dict):
        return {k: mascarar(v, str(k)) for k, v in valor.items()}
    if isinstance(valor, (list, tuple)):
        return [mascarar(v, chave) for v in valor]
    if isinstance(valor, str):
        if valor and any(p in chave.lower() for p in ("telefone", "phone", "celular")):
            mascarado = _mascarar_numero(valor)
            return mascarado if mascarado != valor else "***"  # campo de telefone: nunca sai inteiro
        return _CANDIDATO.sub(lambda m: _mascarar_numero(m.group()), valor)
    return valor


# ---------------- Etapas do trace ----------------

class _Nada:
    """Etapa que não faz nada (rastreamento desligado ou falhou)."""
    def fim(self, *_, **__):
        pass


class _Etapa:
    def __init__(self, run):
        self.run = run

    def fim(self, saidas=None, erro=None, metadados=None):
        try:
            if metadados:
                self.run.add_metadata(mascarar(metadados))
            self.run.end(outputs=mascarar(saidas) if saidas is not None else None, error=erro)
        except Exception as e:
            print(f"LANGSMITH: falha ao fechar etapa: {e!r}", flush=True)


@contextmanager
def turno(nome, entradas, metadados=None, tags=None):
    """A execução pai de uma mensagem. As etapas criadas dentro dela viram filhas."""
    if not ativo():
        yield _Nada()
        return
    try:
        contexto = tracing_context(enabled=True, client=_estado["cliente"], project_name=_estado["projeto"])
        contexto.__enter__()
    except Exception as e:
        print(f"LANGSMITH: falha ao abrir o turno: {e!r}", flush=True)
        yield _Nada()
        return
    try:
        with etapa(nome, "chain", entradas, metadados, tags) as e:
            yield e
    finally:
        try:
            contexto.__exit__(None, None, None)
        except Exception:
            pass


@contextmanager
def etapa(nome, tipo, entradas, metadados=None, tags=None):
    """Uma etapa (tipo "chain", "llm" ou "tool"). Se o código dentro dela der erro, o erro fica registrado no trace
    e continua subindo normalmente (o app trata como sempre tratou)."""
    if not ativo():
        yield _Nada()
        return
    try:
        cm = trace(nome, tipo, inputs=mascarar(entradas), metadata=mascarar(metadados or {}), tags=tags,
                   client=_estado["cliente"], project_name=_estado["projeto"])
        run = cm.__enter__()
    except Exception as e:
        print(f"LANGSMITH: falha ao abrir etapa {nome}: {e!r}", flush=True)
        yield _Nada()
        return
    try:
        yield _Etapa(run)
    except BaseException as erro:
        try:
            cm.__exit__(type(erro), erro, erro.__traceback__)
        except Exception:
            pass
        raise
    else:
        try:
            cm.__exit__(None, None, None)
        except Exception as e:
            print(f"LANGSMITH: falha ao enviar etapa {nome}: {e!r}", flush=True)


def resumo_gemini(resposta):
    """O que interessa de uma resposta do Gemini: texto, funções pedidas e tokens (no formato que o LangSmith soma)."""
    saida = {"texto": None, "funcoes_pedidas": []}
    try:
        saida["funcoes_pedidas"] = [{"nome": c.name, "argumentos": dict(c.args or {})} for c in (resposta.function_calls or [])]
        if not saida["funcoes_pedidas"]:
            saida["texto"] = resposta.text
        uso = getattr(resposta, "usage_metadata", None)
        if uso:
            entrada, saida_t = uso.prompt_token_count or 0, uso.candidates_token_count or 0
            saida["usage_metadata"] = {"input_tokens": entrada, "output_tokens": saida_t,
                                       "total_tokens": uso.total_token_count or entrada + saida_t}
    except Exception as e:
        saida["aviso"] = f"não consegui ler a resposta: {e!r}"
    return saida

