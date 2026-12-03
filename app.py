"""App iFood Comer Fora (protótipo do case). Rode com: streamlit run app.py

Três telas, seguindo a jornada do cliente:
- Celular (antes de sair): agente de IA que ajuda a escolher aonde ir (clima, distância, espera, promoções),
  manda a rota e reserva ou entra na fila remota.
- Totem (na chegada): botões, sem IA. Confirma reserva, entra na fila, ativa promoções e mostra o Cashback (Giftback) do restaurante.
- Painel do restaurante: o que celular e totem gravaram, o Copiloto e o cardápio por foto.
"""

import os
from datetime import datetime
from zoneinfo import ZoneInfo

import altair as alt
import pandas as pd
import streamlit as st
from sqlalchemy import text
from streamlit_js_eval import get_geolocation

import agente
import cardapio
import clima
import copiloto
import mapa
import observabilidade
from ferramentas import (CATALOGO, DIAS, MAX_NOME, senha_da_fila, texto_da_espera, PASTA as PASTA_DADOS, MAX_PESSOAS, RESTAURANTES, Ferramentas, celular, conectar_banco,
                         banco_conecta, origem_da_localizacao, origem_do_bairro,
                         promocoes_do_copiloto, situacao_da_promocao)

st.set_page_config(page_title="iFood Comer Fora", page_icon="🍽️", layout="centered")
FUSO = ZoneInfo("America/Sao_Paulo")
# Regra da casa: nenhum texto cortado em botão. O Streamlit corta rótulos longos com "..."; aqui eles quebram a linha.
st.markdown("""<style>
.stButton button, .stFormSubmitButton button, [data-testid="stPopover"] button {height: auto; min-height: 2.5rem;}
.stButton button *, .stFormSubmitButton button *, [data-testid="stPopover"] button * {
    white-space: normal !important; overflow: visible !important; text-overflow: clip !important;}
</style>""", unsafe_allow_html=True)


def config(nome, padrao=None):
    """Lê de .streamlit/secrets.toml (ou dos Secrets do Streamlit Cloud) ou de variável de ambiente."""
    try:
        if nome in st.secrets:
            return st.secrets[nome]
    except Exception:
        pass
    return os.environ.get(nome, padrao)


observabilidade.configurar(config)  # LangSmith: só liga com LANGSMITH_API_KEY nos Secrets (senão, nada muda)


@st.cache_resource
def banco():
    return conectar_banco(config("DATABASE_URL"))


@st.cache_data(ttl=60, show_spinner=False)
def banco_ok():
    return banco_conecta(banco())


# ----------------------------------------------------------------- barra lateral

DEMO = [r for r in CATALOGO["restaurantes"] if r["destaque_demo"]]
COM_TOTEM = DEMO + [r for r in CATALOGO["restaurantes"] if r["tem_totem"] and not r["destaque_demo"]]
# Todo restaurante do Comer Fora tem conta e recebe fila e reserva pelo celular, então todos têm painel (com ou sem totem).
TODOS = DEMO + sorted((r for r in CATALOGO["restaurantes"] if not r["destaque_demo"]), key=lambda r: r["nome"])

# Contas fictícias da demo: quem testa escolhe uma na barra lateral e vê o nome e o telefone para usar
# (ex.: confirmar a reserva no totem). Cada conta parte de um bairro, que muda o mapa e as distâncias do Voltinha.
CONTAS = {
    "Ariel": {"nome": "Ariel", "telefone": "(11) 90000-2027", "bairro": "Pinheiros"},
    "Rafa": {"nome": "Rafa", "telefone": "(11) 90000-2028", "bairro": "Vila Mariana"},
}


def trocar_conta():
    """Ao escolher outra conta, o bairro volta ao bairro dessa conta (a pessoa ainda pode mudar depois)."""
    st.session_state.w_bairro = CONTAS[st.session_state.w_conta]["bairro"]

BAIRROS = sorted({r["bairro"] for r in CATALOGO["restaurantes"]})

# Escolhas da barra lateral que só aparecem em algumas telas. O Streamlit apaga o valor de um campo que some da tela;
# guardar de novo no início de cada execução mantém a escolha ao ir ao painel e voltar (e a conversa não recomeça).
for campo, padrao in {"w_conta": "Ariel", "w_local": False, "w_bairro": "Pinheiros", "w_clima": "Real (Open-Meteo)"}.items():
    st.session_state[campo] = st.session_state.get(campo, padrao)
for campo in ("w_totem", "w_painel"):
    if campo in st.session_state:
        st.session_state[campo] = st.session_state[campo]

if "aviso_feedback" not in st.session_state:  # uma vez por visita, antes de tudo
    st.session_state.aviso_feedback = True
    st.toast("Seu feedback é muito importante! Tem alguma sugestão? Manda pra mim! E-mail no fim da barra lateral esquerda.",
             icon="💬", duration="infinite")  # fica até a pessoa fechar no X

with st.sidebar:
    tela = st.radio("Tela", ["📱 Celular (antes de sair)", "🏪 Totem (na chegada)", "📊 Painel do restaurante"])
    if tela.startswith("📱"):
        usar_local = st.toggle("📍 Usar minha localização", key="w_local", help="O navegador pede permissão. A localização vale só para "
                               "esta conversa e não é gravada no banco. Sem permissão, usa o bairro abaixo.")
        bairro = st.selectbox("Se não, você está em" if usar_local else "Você está em", BAIRROS, key="w_bairro")
    elif tela.startswith("🏪"):
        totem_id = st.selectbox("Restaurante", [r["id"] for r in COM_TOTEM], key="w_totem",
                                format_func=lambda i: f"{RESTAURANTES[i]['nome']} · {RESTAURANTES[i]['culinaria']}",
                                help="Só os restaurantes que já têm totem na porta.")
    else:
        totem_id = st.selectbox("Restaurante", [r["id"] for r in TODOS], key="w_painel",
                                format_func=lambda i: f"{RESTAURANTES[i]['nome']} · {RESTAURANTES[i]['culinaria']}"
                                                      + ("" if RESTAURANTES[i]["tem_totem"] else " · sem totem"),
                                help=f"Os {len(TODOS)} restaurantes têm conta no Comer Fora e recebem fila e reserva pelo celular. "
                                     "Os que têm totem também recebem quem chega na porta.")
    simular = st.toggle("Simular data e hora", help="Útil para demonstrar fora do horário de funcionamento.")
    agora = datetime.now(FUSO).replace(second=0, microsecond=0)
    if simular:
        data = st.date_input("Data", agora.date(), format="DD/MM/YYYY")
        hora = st.time_input("Hora", agora.replace(hour=20, minute=0).time())
        agora = datetime.combine(data, hora, tzinfo=FUSO)
    if not tela.startswith("📊"):  # o clima vai para o Voltinha (celular e totem), nunca como aviso na tela
        modo_clima = st.selectbox("Clima", ["Real (Open-Meteo)", "Simular chuva", "Simular calor", "Simular frio"], key="w_clima")
    if not tela.startswith("📊"):
        with st.container(border=True):
            st.selectbox("👤 Conta da demo", list(CONTAS), key="w_conta", on_change=trocar_conta,
                         help="Trocar de conta começa outra conversa no celular, e o bairro volta ao da conta.")
            conta = CONTAS[st.session_state.w_conta]
            st.markdown(f"📞 {conta['telefone']}  \n🏠 Bairro padrão: {conta['bairro']}")
            st.caption("Fictícia. No celular, o Voltinha já usa esse nome e telefone. No totem, digite o telefone para "
                       "confirmar a reserva, ver o Cashback ou guardar cupons.")
    st.caption("Dados 100% fictícios, criados para o case. Nenhum dado real do iFood ou de pessoas.")
    st.caption(observabilidade.situacao())  # rastreamento do Voltinha: ligado ou desligado, e por quê
    st.divider()
    st.caption("Feito por **Petkovic Januário**  \n[petkovic_jn@outlook.com](mailto:petkovic_jn@outlook.com)")


# ----------------------------------------------------------------- comum

def mostrar(resultado, sucesso):
    """Mostra o resultado de uma função de ferramentas.py."""
    if resultado.get("ok"):
        st.success(sucesso.format(**resultado))
    else:
        st.error(resultado.get("erro") or resultado.get("motivo"))


def telefone_com_consentimento(chave, rotulo="Telefone (opcional)"):
    telefone = st.text_input(rotulo, key=f"tel_{chave}", placeholder="(11) 91234-5678", max_chars=20)
    ok = st.checkbox("Autorizo usar meu telefone para avisar a vez e guardar cupons e Cashback", key=f"lgpd_{chave}")
    telefone, erro = celular(telefone)  # a mesma validação das funções: celular com DDD
    if erro:
        st.error(f"Confira o telefone: {erro}.")
        return None  # None = digitou errado (bloqueia o envio); "" = não quis informar
    if telefone and not ok:  # antes o número sumia calado e a pessoa achava que tinha deixado o telefone
        st.error("Para guardar o telefone, marque a autorização. Se não quiser deixar, apague o número.")
        return None
    return telefone if ok else ""


def novo_atendimento(chave, criar):
    """Recria o atendimento de UMA tela quando muda o contexto dela (lugar, horário ou clima). Cada tela guarda o seu:
    ir ao painel conferir uma reserva e voltar ao celular não apaga a conversa do celular."""
    qual = chave[0]  # "celular" ou "totem"
    if st.session_state.get(f"contexto_{qual}") != chave:
        st.session_state[f"contexto_{qual}"] = chave
        st.session_state[f"atendimento_{qual}"] = criar()
        if qual == "totem":
            st.session_state.modo = "inicio"
        encerrar_conversa(qual)
    atendimento = st.session_state[f"atendimento_{qual}"]
    atendimento.agora = agora  # o relógio anda: sem isso, quem abriu às 17h continuaria vendo "fechado" às 20h35
    return atendimento


# ----------------------------------------------------------------- celular: antes de sair (único lugar com o agente)

def clima_simulado_ou_real(origem):
    if modo_clima == "Simular chuva":
        return {"temperatura_c": 19, "chovendo": True}
    if modo_clima == "Simular calor":
        return {"temperatura_c": 31, "chovendo": False}
    if modo_clima == "Simular frio":
        return {"temperatura_c": 12, "chovendo": False}
    return clima.clima_agora(origem["lat"], origem["lng"])  # None se a API falhar


def origem_do_celular():
    """De onde a pessoa sai: a localização do navegador (se ela permitir) ou o bairro escolhido. Nada disso vai para o banco."""
    if usar_local:
        local = get_geolocation(component_key="localizacao")  # None enquanto o navegador não responde
        if local and "coords" in local:
            origem = origem_da_localizacao(local["coords"]["latitude"], local["coords"]["longitude"])
            if origem:
                return origem, None
            return origem_do_bairro(bairro), f"Você parece estar fora da área do piloto. Usando {bairro}."
        if local and "error" in local:
            return origem_do_bairro(bairro), f"Sem permissão de localização. Usando {bairro}."
        return origem_do_bairro(bairro), "Aguardando a permissão de localização do navegador..."
    return origem_do_bairro(bairro), None


def tela_celular():
    origem, aviso_local = origem_do_celular()
    conta = CONTAS[st.session_state.w_conta]  # outra conta = outra conversa (o prompt já leva o nome e o telefone)
    # Com a localização do navegador, a chave não usa as coordenadas: o GPS oscila e isso apagaria a conversa a cada leitura.
    lugar = "localizacao" if origem["id"] is None and "localização" in origem["nome"] else (origem["lat"], origem["lng"])
    f = novo_atendimento(("celular", conta["nome"], lugar, agora.isoformat() if simular else "agora", modo_clima),
                         lambda: Ferramentas(origem, agora, banco(), clima_simulado_ou_real(origem), canal="celular",
                                             chave_rotas=config("ORS_API_KEY", ""), chave_gemini=config("GEMINI_API_KEY")))
    f.origem = origem  # posição mais recente (a conversa continua)
    f.conta = conta  # conta aberta no celular: o Voltinha usa nome e telefone sem perguntar (o Confirmar continua)
    st.title(f"E aí, {conta['nome']}. Tá com fome de quê? Fala comigo!")  # nome da conta logada
    onde = f"perto de você ({origem['bairro']})" if origem["id"] is None and "localização" in origem["nome"] else f"você está em {bairro}"
    st.caption(f"iFood Comer Fora · {onde} · {agora.strftime('%d/%m %H:%M')} · {clima.descrever(f.clima)}")
    if aviso_local:
        st.caption("📍 " + aviso_local)
    mapa_do_celular(f, "celular")
    chave = config("GEMINI_API_KEY")
    if not chave:
        st.error("Falta a chave do Gemini (GEMINI_API_KEY nos Secrets).")
        return
    conversa_com_voltinha(f, "celular", chave, altura=380, saudacao=
        f"Oi, {conta['nome']}! Sou o **Voltinha** e tô aqui pra te ajudar a escolher aonde ir. Diz pra mim, tá com fome de quê? "
        "Alguma culinária específica? Desejando algum prato? Te ajudo a saber mais sobre os restaurantes, como chegar lá, "
        "seus cardápios, benefícios e até guardo seu lugar na fila ou reservo, se preferir!")


def destaque_do_mapa(prefixo):
    """O que o mapa mostra, pela resposta mais recente do Voltinha que mexeu nele (depois do último "Ver os de perto"):
    o pedido da função mostrar_no_mapa ("todos", lista de ids ou [] = os de perto) ou, sem ele, os restaurantes citados."""
    mensagens = st.session_state.get(f"{prefixo}_mensagens", [])
    desde = st.session_state.get(f"{prefixo}_mapa_todos", -1)
    for i in range(len(mensagens) - 1, desde, -1):
        pedido = mensagens[i].get("mapa")
        if pedido:
            return "todos" if pedido["modo"] == "todos" else pedido.get("ids", [])
        if mensagens[i].get("citados"):
            return mensagens[i]["citados"]
    return []


def mapa_do_celular(f, prefixo):
    """Mapa acima da conversa. Sem filtro: a pessoa e os restaurantes de perto. Quando o Voltinha cita lugares, só eles."""
    destaque = destaque_do_mapa(prefixo)
    with st.container(key="mapa_celular"):
        if destaque:
            texto, botao = st.columns([3, 1], vertical_alignment="center")
            n = len(CATALOGO["restaurantes"]) if destaque == "todos" else len(destaque)
            texto.caption(f"📍 Todos os {n} restaurantes do Comer Fora na cidade. Toque num ícone para ver os detalhes."
                          if destaque == "todos" else
                          f"📍 {'O lugar' if n == 1 else f'Os {n} lugares'} que o Voltinha citou. Toque no ícone para ver os detalhes.")
            if botao.button("Ver os de perto", icon=":material/near_me:", width="stretch"):
                st.session_state[f"{prefixo}_mapa_todos"] = len(st.session_state[f"{prefixo}_mensagens"]) - 1
                st.rerun()
        else:
            st.caption("📍 Você e os restaurantes por perto. Toque num ícone para ver os detalhes (cinza = fechado agora).")
        mapa.mostrar_mapa(f, destaque, chave=f"{prefixo}_mapa")


def conversa_com_voltinha(f, prefixo, chave, saudacao, altura=None):
    """A caixa de diálogo com o Voltinha (celular e totem). O que ele pode fazer depende de f (no totem, só a casa).
    Com altura (celular, que tem o mapa em cima), a conversa rola dentro de uma caixa e o mapa não sai da tela."""
    conversa, mensagens = f"{prefixo}_conversa", f"{prefixo}_mensagens"
    if conversa not in st.session_state:
        st.session_state[conversa] = agente.criar_conversa(chave, config("GEMINI_MODEL", "gemini-3.5-flash-lite"), f)
        st.session_state[mensagens] = [{"papel": "assistant", "texto": saudacao}]
    caixa = st.container(height=altura, key=f"{prefixo}_caixa_conversa") if altura else st.container()
    # on_submit guarda a mensagem antes de a tela ser redesenhada: se outra atualização (mapa, localização, outro toque)
    # interromper esta, a mensagem não se perde e a resposta sai na próxima.
    st.chat_input("Escreva aqui...", max_chars=agente.LIMITE_CARACTERES, key=f"{prefixo}_entrada",
                  on_submit=guardar_pergunta, args=(prefixo,))
    with caixa:
        mostrar_conversa(f, conversa, mensagens, f"{prefixo}_caixa_conversa" if altura else None)
    if altura:
        rolar_para_o_fim(f"{prefixo}_caixa_conversa", len(st.session_state[mensagens]))
    confirmar_e_registro(f, mensagens)


def guardar_pergunta(prefixo):
    texto = (st.session_state.get(f"{prefixo}_entrada") or "").strip()
    if texto and f"{prefixo}_mensagens" in st.session_state:
        st.session_state[f"{prefixo}_mensagens"].append({"papel": "user", "texto": texto})


def sem_resposta(lista):
    """Mensagens da pessoa depois da última resposta do Voltinha (normalmente uma; mais se ela mandou outra enquanto ele respondia)."""
    pendentes = []
    for m in reversed(lista):
        if m["papel"] != "user":
            break
        pendentes.insert(0, m["texto"])
    return pendentes


def mostrar_conversa(f, conversa, mensagens, caixa_rolavel=None):
    for m in st.session_state[mensagens]:
        with st.chat_message(m["papel"]):
            st.markdown(m["texto"])
            if m.get("ferramentas"):
                st.caption("🔎 Consultou: " + ", ".join(dict.fromkeys(CONSULTAS.get(n, "dados") for n in m["ferramentas"])))
    pendentes = sem_resposta(st.session_state[mensagens])
    if pendentes:
        pergunta = "\n".join(pendentes)
        with st.chat_message("assistant"):  # três pontinhos enquanto o Voltinha "digita"
            digitando = st.empty()
            digitando.markdown(DIGITANDO, unsafe_allow_html=True)
            if caixa_rolavel:  # a pergunta e os três pontinhos ficam à vista enquanto o Voltinha responde
                rolar_para_o_fim(caixa_rolavel, len(st.session_state[mensagens]))
            f.mapa_pedido = None  # só vale o pedido desta resposta
            try:
                resposta, usadas = agente.perguntar(st.session_state[conversa], pergunta, f)
            except Exception as erro:  # limite do plano grátis, rede, chave inválida...
                print(f"ERRO DO AGENTE: {erro!r}", flush=True)  # aparece no log do Streamlit (Manage app)
                resposta, usadas = f"Tive um problema para responder agora. Tente de novo em instantes. ({type(erro).__name__}: {str(erro)[:300]})", []
            # guarda a resposta antes de qualquer comando de tela: se esta atualização for interrompida, ela não se perde
            st.session_state[mensagens].append({"papel": "assistant", "texto": resposta, "ferramentas": usadas,
                                                "mapa": getattr(f, "mapa_pedido", None),  # pedido de mostrar_no_mapa, se houve
                                                "citados": mapa.citados(resposta)})  # senão, o mapa destaca os citados (sem IA)
            digitando.empty()
        st.rerun()


def rolar_para_o_fim(chave, n_mensagens):
    """Leva a caixa da conversa até a última mensagem (o Streamlit abre a caixa rolável no topo).
    n_mensagens muda o script a cada mensagem nova, para ele rodar de novo."""
    st.iframe(f"""<script>
    const rolar = () => {{
      const caixa = window.parent.document.querySelector('.st-key-{chave}');
      if (!caixa) return;
      for (const el of [caixa, ...caixa.querySelectorAll('div')]) {{
        if (el.scrollHeight > el.clientHeight + 4 && getComputedStyle(el).overflowY !== 'visible') el.scrollTop = el.scrollHeight;
      }}
    }};
    rolar(); setTimeout(rolar, 300); setTimeout(rolar, 1000);  // {n_mensagens}
    </script>""", height=1)


def confirmar_e_registro(f, mensagens):
    if f.pendente:  # o agente pediu para gravar: só grava se a pessoa tocar em Confirmar
        with st.container(border=True):
            st.markdown(f"**Confirma?** {f.pendente['descricao']}")
            st.caption("Confira os dados acima: só é gravado quando você toca em Confirmar.")
            sim, nao = st.columns(2)
            if sim.button("✅ Confirmar", type="primary", width="stretch"):
                st.session_state[mensagens].append({"papel": "assistant", "texto": resultado_em_texto(f.confirmar_pendente())})
                st.rerun()
            if nao.button("Cancelar", width="stretch"):
                f.pendente = None
                st.session_state[mensagens].append({"papel": "assistant", "texto": "Cancelado. Nada foi gravado."})
                st.rerun()
    if f.registro:
        st.success("Feito nesta conversa: " + " · ".join(f.registro))


# Balão "digitando" (três pontinhos), só CSS. Quem pede menos movimento no sistema vê os pontinhos parados.
DIGITANDO = """<style>
.voltinha-digitando {display: inline-flex; gap: 5px; padding: 8px 2px;}
.voltinha-digitando span {width: 8px; height: 8px; border-radius: 50%; background: #9aa0a6; animation: voltinha-pontos 1.2s infinite ease-in-out;}
.voltinha-digitando span:nth-child(2) {animation-delay: .2s;}
.voltinha-digitando span:nth-child(3) {animation-delay: .4s;}
@keyframes voltinha-pontos {0%, 60%, 100% {opacity: .3; transform: translateY(0);} 30% {opacity: 1; transform: translateY(-4px);}}
@media (prefers-reduced-motion: reduce) {.voltinha-digitando span {animation: none; opacity: .6;}}
</style><div class="voltinha-digitando" aria-label="Voltinha está digitando"><span></span><span></span><span></span></div>"""


def encerrar_conversa(prefixo):
    """Apaga a conversa (no totem, a próxima pessoa não vê o que a anterior escreveu)."""
    for chave in (f"{prefixo}_conversa", f"{prefixo}_mensagens", f"{prefixo}_ferramentas", f"{prefixo}_mapa_todos"):
        st.session_state.pop(chave, None)


# O que a tela mostra embaixo de cada resposta (para auditar), sem expor os nomes internos das funções.
CONSULTAS = {"buscar_restaurantes": "restaurantes", "buscar_prato": "cardápios", "ver_restaurante": "detalhes do restaurante",
             "ver_promocoes": "promoções", "entrar_na_fila": "fila", "reservar_mesa": "reservas", "ativar_promocao": "cupons",
             "mostrar_no_mapa": "mapa", "horarios_livres": "horários livres", "ver_reserva": "reservas",
             "cancelar_reserva": "reservas", "fazer_checkin": "reservas", "sair_da_fila": "fila"}


def resultado_em_texto(res):
    if not res.get("ok"):
        return "Não deu certo: " + str(res.get("erro") or res.get("motivo"))
    if res.get("saiu_da_fila"):
        return f"Pronto, você saiu da fila do {res['restaurante']} (senha {res['senha']})."
    if res.get("cancelada"):
        return (f"Reserva {res['codigo']} cancelada em {res['restaurante']} ({res['data'][8:10]}/{res['data'][5:7]} às "
                f"{res['hora']}). A mesa ficou livre para outras pessoas.")
    if res.get("chegada"):
        nome = "" if res["nome"] in ("", "cliente") else f", {res['nome']}"
        return f"Check-in feito! Bem-vindo{nome}. Reserva {res['codigo']} das {res['hora']} para {res['pessoas']} pessoas: já avisamos a casa."
    if "senha" in res:
        return (f"Pronto, você está na fila de {res['restaurante']}! **Anota aí! Sua senha é {res['senha']}.** "
                + texto_da_espera(res["posicao"], res["espera_estimada_min"]))
    if "codigo" in res:
        return (f"Reserva confirmada em {res['restaurante']}, {res['data']} às {res['hora']}, {res['pessoas']} pessoas. "
                f"**Anota aí! Seu código de reserva é {res['codigo']}.**")
    return f"Cupom guardado no seu telefone ({res['titulo']}). **Anota aí! Seu cupom é {res['cupom']}.** " + " ".join(res.get("condicoes", []))


# ----------------------------------------------------------------- totem: na chegada (botões, sem IA)
# O totem é do restaurante: não recomenda outros lugares, só atende quem chegou.

def tela_totem():
    r = RESTAURANTES[totem_id]
    f = novo_atendimento(("totem", totem_id, agora.isoformat() if simular else "agora", modo_clima),
                         lambda: Ferramentas(r, agora, banco(), canal="totem"))
    st.title(f"🍽️ {r['nome']}")
    info = f.ver_restaurante()
    if info["aberto_agora"]:
        st.caption(f"Bem-vindo! · {agora.strftime('%d/%m %H:%M')} · "
                   f"**Espera agora: {info['espera_estimada_min']} min** ({info['mesas_na_fila']} {'mesa' if info['mesas_na_fila'] == 1 else 'mesas'} na fila)")
    else:
        st.caption(f"Bem-vindo! · {agora.strftime('%d/%m %H:%M')} · **Fechado agora**")
    if info["sobre"] or info["comodidades"]:
        with st.expander("ℹ️ Sobre a casa"):
            st.write(info["sobre"])
            if info["comodidades"]:
                st.markdown("**O que você pode aproveitar:** " + " · ".join(info["comodidades"]))

    modo = st.session_state.modo
    if modo != "inicio" and st.button("← Voltar" + (" (encerra a conversa)" if modo == "voltinha" else "")):
        st.session_state.modo = "inicio"
        encerrar_conversa("totem")  # totem é de todos: a conversa some ao sair
        st.rerun()
    chave = config("GEMINI_API_KEY")
    if chave and modo != "voltinha":
        botao_flutuante_do_voltinha()

    if modo == "inicio":
        botoes = [("🍽️ Escolher uma mesa ou entrar na fila", "fila"), ("📖 Cardápio", "cardapio"),
                  ("🏷️ Promoções e Cashback", "promocoes")]
        if r["aceita_reserva"]:  # nem todo restaurante aceita reserva: sem reserva, o totem só mostra fila e promoções
            botoes.insert(0, ("📅 Tenho reserva", "reserva"))
        for coluna, (rotulo, destino) in zip(st.columns(len(botoes)), botoes):
            if coluna.button(rotulo, width="stretch", type="primary" if destino == "fila" else "secondary"):
                st.session_state.modo = destino
                st.rerun()
    elif modo == "cardapio":  # direto da base, sem IA
        for p in info["pratos"]:
            with st.container(border=True):
                st.markdown(f"**{p['nome']}** · R$ " + f"{p['preco_reais']:.2f}".replace(".", ","))
                if p["descricao"]:
                    st.caption(p["descricao"])
                detalhes = []
                if p["ingredientes"]:
                    detalhes.append("Principais ingredientes: " + ", ".join(p["ingredientes"]))
                if p["calorias_estimadas_kcal"]:
                    detalhes.append(f"cerca de {p['calorias_estimadas_kcal']} kcal (estimativa)")
                if p["tags"]:
                    detalhes.append(" · ".join(TAGS.get(t, t.replace("_", " ")) for t in p["tags"]))
                if detalhes:
                    st.caption(" — ".join(detalhes))
        st.caption("Calorias são estimativas. Em caso de alergia ou restrição, confirme com a equipe.")
    elif modo == "voltinha":
        if "totem_ferramentas" not in st.session_state:  # mesmo agente do celular, preso a esta casa pelo código
            st.session_state.totem_ferramentas = Ferramentas(r, agora, banco(), clima_simulado_ou_real(r), canal="totem", com_agente=True)
        st.session_state.totem_ferramentas.agora = agora  # mesmo motivo: o horário acompanha o relógio
        conversa_com_voltinha(st.session_state.totem_ferramentas, "totem", chave,
                              f"Oi! Sou o **Voltinha**. Posso te contar do cardápio e dos benefícios daqui, "
                              "te colocar na fila ou ver sua reserva. Fala comigo!")
    elif modo == "reserva":
        with st.form("chegada"):
            busca = st.text_input("Código da reserva (RES-XXXX) ou telefone")
            if st.form_submit_button("Confirmar chegada", type="primary"):
                mostrar(f.confirmar_chegada(busca), "Bem-vindo, {nome}! Reserva {codigo} das {hora} para {pessoas} pessoas confirmada.")
    elif modo == "fila" and f.mesa_livre_agora():  # ninguém esperando: a pessoa escolhe onde sentar, sem fila
        st.success("**Tem mesa livre agora!** Escolha onde quer sentar.")
        with st.form("mesa"):
            lugares = ["Salão"] + (["Área externa"] if r["area_externa"] else [])
            lugar = st.radio("Onde prefere sentar?", lugares, horizontal=True)
            nome = st.text_input("Seu nome", max_chars=MAX_NOME)
            pessoas = st.number_input("Quantas pessoas?", 1, MAX_PESSOAS, value=None, placeholder="Digite de 1 a 10",
                                      help="Até 10 pessoas, o padrão do Comer Fora.")
            telefone = telefone_com_consentimento("mesa", "Telefone: guardamos seu Cashback e cupons (opcional)")
            enviar = st.form_submit_button("Ir para a mesa", type="primary")
            if enviar and not pessoas:
                st.error("Diga quantas pessoas são.")
            elif enviar and telefone is not None:
                res = f.sentar_agora(nome or "Cliente", pessoas, telefone, lugar.lower())
                mostrar(res, "Pode entrar! Escolha uma mesa livre " + ("na área externa" if lugar == "Área externa" else "no salão")
                        + " e bom apetite.")
                for p in res.get("promocoes_exclusivas_do_totem", []):
                    st.info(f"Presente do totem: {p['titulo']}. Ative em Promoções e Cashback.")
    elif modo == "fila":
        if info["aberto_agora"]:
            st.info(f"Sem mesa livre agora. Entre na fila: a espera é de uns {info['espera_estimada_min']} min.")
        with st.form("fila"):
            nome = st.text_input("Nome para chamar", max_chars=MAX_NOME)
            pessoas = st.number_input("Quantas pessoas?", 1, MAX_PESSOAS, value=None, placeholder="Digite de 1 a 10",
                                      help="Até 10 pessoas, o padrão do Comer Fora.")  # sem valor pronto: a pessoa informa
            telefone = telefone_com_consentimento("fila", "Telefone: avisamos quando a mesa estiver pronta (opcional)")
            enviar = st.form_submit_button("Entrar na fila", type="primary")
            if enviar and not pessoas:
                st.error("Diga quantas pessoas são.")
            elif enviar and telefone is not None:
                res = f.entrar_na_fila(nome or "Cliente", pessoas, telefone)
                mostrar(res, "Pronto! **Anota aí! Sua senha é {senha}.** " + texto_da_espera(res.get("posicao"), res.get("espera_estimada_min")))
                if res.get("ok") and not telefone:
                    st.info("Sem telefone, fique de olho no painel da entrada. Com telefone, avisamos você e guardamos seu Cashback.")
                for p in res.get("promocoes_exclusivas_do_totem", []):
                    st.info(f"Presente do totem: {p['titulo']}. Ative em Promoções e Cashback.")
    elif modo == "promocoes":
        telefone = telefone_com_consentimento("promo", "Seu telefone (para guardar cupons e ver seu Cashback)")
        if telefone:
            gb = f.ver_giftback(telefone)
            st.info(f"Seu Cashback aqui: R$ {gb['saldo_reais']:.2f}. {gb['programa']}")
        promos = [p for p in f.ver_promocoes() if p.get("valida")]
        if not promos:
            st.info("Nenhuma promoção válida agora.")
        for p in promos:
            with st.container(border=True):
                st.markdown(f"**{p['titulo']}**" + (" · exclusiva do totem" if p["exclusiva_do_totem"] else ""))
                if p["beneficio"]:
                    st.caption(p["beneficio"])
                st.caption("; ".join(p["regras"]))
                if st.button("Ativar no meu telefone", key=p["codigo"], disabled=not telefone):
                    res = f.ativar_promocao(p["codigo"], telefone)
                    mostrar(res, "Cupom guardado no seu telefone. **Anota aí! Seu cupom é {cupom}.**")
                    for condicao in res.get("condicoes", []):
                        st.info(condicao)

    if f.registro:
        st.caption("Gravado neste atendimento: " + " · ".join(f.registro))


TAGS = {"sem_gluten": "sem glúten", "reforcado": "reforçado", "para_dividir": "para dividir"}


def botao_flutuante_do_voltinha():
    """Botão fixo no canto da tela do totem, com o balão. Abre a caixa de diálogo com o Voltinha."""
    # bottom 88px: o Streamlit Cloud põe o selo e a foto do dono no canto inferior direito; o botão fica acima deles.
    # A animação roda 3 vezes ao abrir a tela e para; quem pede menos movimento no sistema não vê animação.
    st.markdown("""<style>
    .st-key-voltinha_flutuante {position: fixed; right: 24px; bottom: 88px; z-index: 1000; width: auto;}
    .st-key-voltinha_flutuante button {background: #EA1D2C; color: #fff; border: none; padding: 10px 18px; max-width: 70vw;
        border-radius: 20px 20px 4px 20px; box-shadow: 0 4px 12px rgba(0,0,0,.25); animation: voltinha-pulo .7s ease-in-out .6s 3;}
    .st-key-voltinha_flutuante button p {font-size: 1.05rem; font-weight: 600;}
    .st-key-voltinha_flutuante button [data-testid="stIconMaterial"] {font-size: 1.6rem;}
    .st-key-voltinha_flutuante button:hover {background: #C8101E; color: #fff;}
    @keyframes voltinha-pulo {0%, 100% {transform: translateY(0) scale(1);} 40% {transform: translateY(-10px) scale(1.06);}
        70% {transform: translateY(0) scale(.98);}}
    @media (prefers-reduced-motion: reduce) {.st-key-voltinha_flutuante button {animation: none;}}
    </style>""", unsafe_allow_html=True)
    with st.container(key="voltinha_flutuante"):  # o próprio balão é o botão; o robô diz que é uma IA
        if st.button("Ei! Quer ajuda? Fala comigo!", icon=":material/smart_toy:", type="primary", help="Voltinha, o assistente com IA do iFood Comer Fora"):
            st.session_state.modo = "voltinha"
            st.rerun()


# ----------------------------------------------------------------- painel do restaurante

def tela_painel():
    r = RESTAURANTES[totem_id]
    st.title(f"📊 Painel · {r['nome']}")
    if not r["tem_totem"]:
        st.caption("Esta casa ainda não tem totem: aqui aparecem a fila e as reservas que chegam pelo celular.")
    if not banco_ok()[0]:
        st.info("O painel volta a funcionar assim que o banco conectar.")
        return
    operacao, aba_copiloto, aba_cardapio = st.tabs(["Operação", "Copiloto", "Cardápio por foto (IA)"])
    with operacao:
        tela_operacao(r)
    with aba_copiloto:
        tela_copiloto(r)
    with aba_cardapio:
        tela_cardapio(r)


def tela_operacao(r):
    st.caption("O que o celular e o totem gravaram no banco. Atualiza a cada clique.")
    with banco().connect() as c:
        fila = pd.read_sql(text("select id, nome_chamada as nome, pessoas, telefone, status, espera_estimada_min, "
                                "criado_em, origem from fila_entradas where restaurante_id = :r order by criado_em"), c, params={"r": r["id"]})
        reservas = pd.read_sql(text("select s.data, s.hora, v.pessoas, v.codigo, v.status, v.origem, u.nome, u.telefone "
                                    "from reservas v join reserva_slots s on s.id = v.slot_id left join usuarios u on u.id = v.usuario_id "
                                    "where v.restaurante_id = :r order by s.data, s.hora"), c, params={"r": r["id"]})
        ativacoes = pd.read_sql(text("select p.titulo, a.codigo_cupom, a.status, a.criado_em, a.origem "
                                     "from promocao_ativacoes a join promocoes p on p.id = a.promocao_id "
                                     "where p.restaurante_id = :r order by a.criado_em"), c, params={"r": r["id"]})

    fila.insert(0, "senha", fila.id.map(senha_da_fila))  # senha curta para chamar (ex.: C12); o id fica só por dentro
    aguardando = fila[fila.status == "aguardando"]
    do_totem = fila[fila.origem == "totem"]
    com_telefone = do_totem.telefone.notna().sum()
    a, e, b, c_, d = st.columns(5)
    a.metric("Na fila agora", len(aguardando))
    e.metric("Fila remota", int((fila.origem == "celular").sum()), help="Entradas na fila feitas pelo celular, antes de sair de casa.")
    b.metric("Reservas", len(reservas))
    c_.metric("Cupons ativados", len(ativacoes), help="Quantas vezes clientes ativaram uma promoção (cupom guardado no telefone).")
    taxa = f"{com_telefone / len(do_totem):.0%}".replace("%", " %") if len(do_totem) else "sem entradas"
    if not r["tem_totem"]:
        d.metric("Telefones captados", "sem totem", help="Este indicador mede o totem: em quantas entradas na fila pela porta o "
                 "cliente deixou o telefone. Esta casa ainda não tem totem (no celular, a conta do iFood já traz o telefone).")
    else:
        d.metric("Telefones captados", f"{com_telefone} de {len(do_totem)}", delta=taxa, delta_color="off", delta_arrow="off",
                 help="Das entradas na fila feitas pelo totem, em quantas o cliente deixou o telefone e autorizou o uso "
                      "(referência do case: 50%). Telefone = canal para CRM, cupons e Cashback.")

    st.subheader("Fila")
    if st.button("Chamar próximo", disabled=aguardando.empty):
        with banco().begin() as c:
            c.execute(text("update fila_entradas set status = 'chamado' where id = :id"), {"id": aguardando.iloc[0].id})
        st.rerun()
    st.dataframe(aguardando.drop(columns="id"), hide_index=True, width="stretch")
    st.subheader("Reservas")
    st.dataframe(reservas, hide_index=True, width="stretch")
    st.subheader("Cupons ativados por clientes")
    st.dataframe(ativacoes, hide_index=True, width="stretch")


def tela_copiloto(r):
    st.caption("O copiloto lê o histórico de fila, acha os horários vazios e sugere uma promoção para eles. "
               + ("Nada vai para o totem sem a sua aprovação." if r["tem_totem"] else
                  "Sem totem, a promoção aprovada vai para o app (o Voltinha oferece no celular). Nada é publicado sem a sua aprovação."))
    vazios, pico = copiloto.horarios_vazios(r["id"])
    if not pico:  # sem histórico de espera (nesta demo, só as casas com totem têm)
        st.info("Ainda não há histórico de fila desta casa. Ele se forma com as entradas na fila pelo celular "
                "(e pelo totem, quando houver); com ele, o Copiloto acha os horários vazios e sugere promoções.")
        return
    limite = copiloto.limite_de_vazio(pico)
    st.markdown("**Mesas na fila em média, por dia e hora**", help=(
        "Cada quadrado mostra quantas mesas costumam estar esperando na fila naquele dia da semana e naquela hora. "
        "É a média das semanas do histórico de espera para aquele dia e hora (não a média dos 7 dias juntos). "
        "Nesta demo o histórico é simulado; num restaurante real, viria das entradas na fila feitas pelo totem e pelo celular. "
        f"Verde = horário vazio: o pico é o dia e hora mais cheios do histórico ({pico} mesas na fila), e um quadrado fica "
        f"verde quando tem até 1/4 disso ({copiloto._num(limite)} mesas). É nesses horários que uma promoção ajuda a trazer "
        "clientes, e é deles que o Copiloto tira a sugestão abaixo. A conta é feita por regra, sem IA."))
    # Mapa de calor: cada quadrado é um dia e uma hora, e verde = vazio (até 1/4 do pico). Substituiu o gráfico de barras
    # e a tabela "Horários vazios", que repetia o que os quadrados verdes já mostram.
    calor = pd.DataFrame(copiloto.movimento_por_dia_e_hora(r["id"]))
    if not calor.empty:
        calor["situacao"] = calor.mesas.map(lambda m: "vazio" if m <= limite else "movimentado")
        dias = calor.sort_values("ordem_dia").dia.unique().tolist()
        base = alt.Chart(calor).encode(x=alt.X("hora:O", title=None, axis=alt.Axis(labelAngle=0)),
                                       y=alt.Y("dia:O", title=None, sort=dias))
        quadros = base.mark_rect(cornerRadius=3).encode(
            color=alt.Color("situacao:N", title=None, legend=alt.Legend(orient="bottom"),
                            scale=alt.Scale(domain=["vazio", "movimentado"], range=["#2e7d32", "#f2b8b5"])),
            tooltip=[alt.Tooltip("dia:N", title="Dia"), alt.Tooltip("hora:O", title="Hora"),
                     alt.Tooltip("mesas:Q", title="Mesas na fila")])
        numeros = base.mark_text(fontSize=12).encode(
            text="mesas:Q", color=alt.condition(alt.datum.situacao == "vazio", alt.value("white"), alt.value("#3c1d1b")))
        st.altair_chart((quadros + numeros).properties(height=230), width="stretch")
    proposta = copiloto.sugerir(banco(), r["id"])  # sem escolha, o horário mais vazio
    if proposta:
        with st.container(border=True):
            st.markdown("**Sugestão de promoção para um horário vazio**")
            # Todos os horários verdes do mapa de calor podem receber promoção; o primeiro da lista é o mais vazio.
            opcoes = sorted(vazios, key=lambda v: (v["grupos_medios"], v["hora"]))
            escolha = st.selectbox("Horário vazio", opcoes, key=f"hora_{r['id']}",
                                   format_func=lambda v: f"{v['hora']} · {v['dias']} · {copiloto._num(v['grupos_medios'])} "
                                                         f"{'mesa' if v['grupos_medios'] <= 1 else 'mesas'} na fila em média",
                                   help="São os quadrados verdes do mapa de calor. O primeiro é o mais vazio.")
            proposta = copiloto.sugerir(banco(), r["id"], int(escolha["hora"][:2])) or proposta
            st.caption("Por quê: " + proposta.justificativa)
            tipo = st.radio("Oferta", ["Cortesia de um prato", "Desconto"], horizontal=True, key=f"tipo_{r['id']}")
            if tipo == "Desconto":
                proposta.tipo, proposta.item_cortesia = "desconto_percentual", ""
                proposta.valor = st.slider("Desconto (%)", 5, copiloto.DESCONTO_MAXIMO, 15, step=5, key=f"desc_{r['id']}")
                proposta.titulo = f"{proposta.valor}% off {proposta.titulo.split(' de cortesia ')[-1]}"
            else:
                nomes = [p["nome"] for p in copiloto.pratos(banco(), r["id"])]
                proposta.item_cortesia = st.selectbox("Prato de cortesia", nomes, key=f"prato_{r['id']}")
                proposta.titulo = f"{proposta.item_cortesia} de cortesia {proposta.titulo.split(' de cortesia ')[-1]}"[:60]
            proposta.titulo = st.text_input("Título que o cliente vê", proposta.titulo, max_chars=60, key=f"tit_{r['id']}_{proposta.titulo}")
            st.markdown(f"{', '.join(DIAS[d - 1] for d in proposta.dias_semana)} · {proposta.hora_inicio}-{proposta.hora_fim} · "
                        f"válida por {proposta.validade_dias} dias")
            st.caption("Regras para o cliente: " + "; ".join(copiloto.regras_em_texto(proposta, r["tem_totem"])))
            problemas = copiloto.conferir(banco(), proposta, r["id"])
            for problema in problemas:
                st.warning("Não pode aprovar: " + problema)
            onde = "no totem" if r["tem_totem"] else "no app"
            if st.button(f"Aprovar e publicar {onde}", disabled=bool(problemas), type="primary"):
                codigo = copiloto.publicar(banco(), proposta, r["id"], agora, r["tem_totem"])
                st.toast(f"Publicada! Código {codigo}. Aparece na lista abaixo; {'o totem' if r['tem_totem'] else 'o Voltinha'} "
                         "oferece no dia e horário dela.")
                st.rerun()
    else:
        st.info("Nenhum horário vazio no histórico deste restaurante.")

    st.markdown("**Promoções criadas pelo copiloto**")
    criadas = [p for p in promocoes_do_copiloto(banco()) if p["restaurante_id"] == r["id"]]
    if not criadas:
        st.caption("Nenhuma ainda.")
        return
    with banco().connect() as c:
        usos = dict(c.execute(text("select promocao_id, count(*) from promocao_ativacoes group by promocao_id")).all())
    st.dataframe(pd.DataFrame([{"situação": situacao_da_promocao(p, agora), "título": p["titulo"], "código": p["codigo"],
                                "válida até": p["valido_ate"], "clientes que ativaram": usos.get(p["id"], 0)} for p in criadas]),
                 hide_index=True, width="stretch")
    ativas = {p["id"]: p["titulo"] for p in criadas if p["ativa"]}
    if ativas:
        escolhida = st.selectbox("Desativar promoção", list(ativas), format_func=ativas.get)
        if st.button("Desativar"):
            copiloto.desativar(banco(), escolhida)
            st.rerun()


# Versões do cardápio da Varanda Rio Vermelho para ver a troca acontecer no totem (imagens fictícias em dados/).
EXEMPLOS_DE_CARDAPIO = {  # 4 cardápios diferentes da mesma casa; o original volta pelo botão "Voltar ao cardápio original"
    "Almoço executivo (1 página)": ["cardapio_varanda_almoco.jpg"],
    "Verão (1 página)": ["cardapio_varanda_verao.jpg"],
    "Frutos do mar (1 página)": ["cardapio_varanda_mar.jpg"],
    "Fim de semana (2 páginas)": ["cardapio_varanda_fds_1.jpg", "cardapio_varanda_fds_2.jpg"],
}


def tela_cardapio(r):
    st.caption("Fotografe o cardápio de papel: a IA lê pratos, preços e categorias, você confere e salva. "
               "O cardápio salvo substitui o atual no totem.")
    chave = config("GEMINI_API_KEY")
    fotos = st.file_uploader("Fotos do cardápio (pode mandar várias páginas)", type=["jpg", "jpeg", "png"],
                             accept_multiple_files=True)
    exemplo = st.selectbox("Ou use um cardápio de exemplo da Varanda Rio Vermelho (fictício)", ["Nenhum"] + list(EXEMPLOS_DE_CARDAPIO),
                           help="Leia e salve um, veja o cardápio no totem da Varanda, depois troque por outro.")
    if exemplo != "Nenhum" and r["id"] != "r043":
        st.caption("Dica: os exemplos são da Varanda Rio Vermelho. Escolha ela em Restaurante para ver a troca no totem dela.")
    if exemplo != "Nenhum":
        imagens = [((PASTA_DADOS / arquivo).read_bytes(), "image/jpeg") for arquivo in EXEMPLOS_DE_CARDAPIO[exemplo]]
    else:
        imagens = [(foto.getvalue(), foto.type) for foto in fotos or []][:6]  # até 6 páginas num pedido só
        if fotos and len(fotos) > 6:
            st.caption("Usei as 6 primeiras fotos.")
    if imagens:
        st.image([dados for dados, _ in imagens], width=200)
        with st.expander("🔍 Ampliar as fotos para conferir"):  # cada página em tamanho grande; o ⤢ da foto abre em tela cheia
            for numero, (dados, _) in enumerate(imagens, 1):
                st.image(dados, caption=f"Página {numero} de {len(imagens)}", width="stretch")
    imagem = bool(imagens)
    chave_lidos = f"cardapio_{r['id']}"
    if st.button("✨ Ler cardápio com IA", disabled=not (imagem and chave), type="primary"):
        with st.spinner("Lendo a foto..."):
            try:
                st.session_state[chave_lidos] = cardapio.ler_foto(chave, config("GEMINI_MODEL", "gemini-3.5-flash-lite"), imagens)
            except Exception as erro:
                st.error(f"Não consegui ler agora. Tente de novo em 1 minuto. ({type(erro).__name__})")
    if not chave:
        st.caption("Falta a chave do Gemini para ler fotos.")

    if chave_lidos in st.session_state:
        st.markdown("**Confira e corrija antes de salvar**")
        tabela = st.data_editor(
            pd.DataFrame(st.session_state[chave_lidos], columns=["nome", "preco", "categoria", "descricao",
                                                               "ingredientes", "calorias_estimadas", "tags"]),
            num_rows="dynamic", hide_index=True, width="stretch",
            column_config={"preco": st.column_config.NumberColumn("preço (R$)", format="%.2f"),
                           "categoria": st.column_config.SelectboxColumn(options=cardapio.CATEGORIAS),
                           "calorias_estimadas": st.column_config.NumberColumn("kcal (se o cardápio trouxer)", format="%d")})
        pratos = tabela.astype(object).where(pd.notna(tabela), None).to_dict("records")  # célula vazia -> None
        problemas = cardapio.conferir(pratos)
        for problema in problemas:
            st.warning(problema)
        if st.button(f"Salvar {len(pratos)} pratos no cardápio de {r['nome']}", disabled=bool(problemas)):
            cardapio.salvar(banco(), r["id"], pratos, chave)
            del st.session_state[chave_lidos]
            st.toast("Cardápio salvo. O totem já mostra os pratos novos.")
            st.rerun()

    importados = cardapio.tem_importado(banco(), r["id"])
    if importados:  # o cardápio salvo fica no banco (vale para todos); este botão desfaz
        st.divider()
        st.caption(f"O totem de {r['nome']} está usando o cardápio importado por foto ({importados} pratos).")
        if st.button("↩️ Voltar ao cardápio original"):
            cardapio.restaurar(banco(), r["id"])
            st.toast("Pronto: o totem voltou ao cardápio original.")
            st.rerun()


conectou, tipo_do_erro = banco_ok()
if not conectou and tela.startswith("📊"):
    st.error(f"O app não conseguiu conectar ao banco de dados ({tipo_do_erro}). Confira o DATABASE_URL nos Secrets: "
             "postgresql://usuario:senha@host:porta/postgres, com um único @ antes do host. Se a senha tiver @, # ou /, "
             "troque por %40, %23 ou %2F. Enquanto isso, nada é gravado. O erro completo está no log (Manage app).")
elif not conectou:
    st.caption("⚠️ Banco de dados desconectado: dá para consultar, mas fila, reserva e cupom não serão gravados agora.")

if tela.startswith("📱"):
    tela_celular()
elif tela.startswith("🏪"):
    tela_totem()
else:
    tela_painel()
