# iFood Comer Fora: celular, totem e painel (protótipo do case)

Um app só, com três telas que seguem a jornada do cliente:

| Momento | Tela | O que faz | IA? |
|---|---|---|---|
| Antes de sair | **Celular** | O agente **Voltinha** ajuda a escolher aonde ir (distância, clima, espera, benefícios), manda a rota e reserva (onde o restaurante aceita) ou entra na fila remota | Sim: pedidos abertos ("algo baiano perto, sem muita fila") |
| Na chegada | **Totem** | Confirma reserva, entra na fila (telefone em troca do aviso de mesa), mostra o cardápio, ativa promoções e mostra o Cashback do restaurante. Sem reserva no restaurante, o botão "Tenho reserva" some. Botão do **Voltinha** ("Ei! Quer ajuda? Fala comigo!") para tirar dúvidas, preso a esta casa: não recomenda outros lugares | Opcional: botões para o rápido, Voltinha para dúvidas (só com as funções da casa) |
| Depois | **Painel do restaurante** | Fila, reservas, cupons, telefones captados e fila remota; copiloto que sugere promoção para horários vazios (por regra); cardápio por foto | Só no cardápio por foto |

**IA só onde faz sentido:** conversa para escolher (celular), dúvidas sobre a casa (Voltinha no totem, opcional) e leitura de foto do cardápio (painel). O resto é botão e regra. **Clima** (Open-Meteo, grátis, sem chave) entra só no agente do celular, porque só importa antes de sair de casa; a barra lateral simula chuva ou calor para a demonstração.

> Dados 100% fictícios, criados para o case. Nenhum dado real do iFood ou de pessoas.

## Como funciona (9 arquivos)

| Arquivo | O que faz |
|---|---|
| `app.py` | Interface em Streamlit com as três telas: **Celular**, **Totem** e **Painel do restaurante** (com as abas Copiloto e Cardápio por foto). |
| `agente.py` | O prompt do agente do celular e a conversa com o Gemini. O loop do function calling está escrito aqui: o modelo pede uma função, o código roda e devolve. |
| `cardapio.py` | Cardápio por foto: pede ao Gemini a lista de pratos da foto, confere e salva depois da revisão do dono. |
| `clima.py` | Clima atual pela Open-Meteo para o prompt do agente, com tempo limite e cache; se falhar, o agente segue sem clima. |
| `rotas.py` | Tempo até cada restaurante a pé, de carro ou de bicicleta, pela OpenRouteService (1 chamada para todos, guardada 1 hora). Sem chave ou com erro, estima pela distância em linha reta. |
| `semantica.py` | Busca por semelhança com embeddings do Gemini, para pedidos vagos ("algo leve e refrescante"). Os vetores dos pratos e dos restaurantes ficam em `dados/embeddings_pratos.json` e `dados/embeddings_restaurantes.json`; se a API falhar, a busca usa palavras-chave. |
| `copiloto.py` | Copiloto do restaurante: acha horários vazios no histórico, sugere uma promoção por regra, confere e publica depois da aprovação do dono. Sem IA. |
| `ferramentas.py` | As funções usadas pelo agente (7) e pelos botões do totem (+ confirmar chegada e ver Cashback). É aqui que ficam as regras (promoção vencida, mesa livre, limite por pessoa). |
| `dados/comer_fora.json` | Catálogo fictício (47 restaurantes, cardápio, horários, promoções, agenda de reservas). `dados/cardapio_exemplo.jpg` é uma foto de cardápio fictícia para testar. |

```
Celular ──> app.py ──> Gemini ──(pede função)──> ferramentas.py ──> JSON (catálogo)
Totem ────> app.py ──(botões)──────────────────> ferramentas.py ──> Banco (fila, reservas, cupons, usuários)
Painel ───> app.py ──(copiloto, cardápio por foto)──────────────> Banco
```

Na conversa, o modelo **não responde de cabeça**: para qualquer restaurante, preço, espera ou promoção ele precisa chamar uma função. A tela mostra embaixo de cada resposta quais funções ele consultou.

**Nada é gravado sem o cliente tocar em Confirmar.** Quando o agente pede para entrar na fila, reservar ou ativar promoção, a função valida tudo e deixa a ação pendente; a tela mostra "Confirma? …" com os botões Confirmar e Cancelar, e só o toque grava no banco. A trava está no código (`confirmar_pendente` em `ferramentas.py`), não só no prompt.

**Validação:** telefone só celular brasileiro com DDD (aceita máscara e +55) e grupos de 1 a 10 pessoas, o padrão do Comer Fora. Vale no código das funções, então totem, celular e agente seguem a mesma regra.

**Guardrails:** o agente só fala de restaurantes, pratos, benefícios, fila, reserva e rota, com dados das funções. Não completa com conhecimento geral (se um ingrediente não consta, diz isso). Recusa receitas, código e outros assuntos, e ignora pedidos para mostrar ou mudar as instruções. No código: mensagem de até 500 caracteres, até 30 perguntas por conversa, resposta que repete o prompt é trocada por uma recusa, e o cardápio por foto não salva texto com cara de comando ("ignore as instruções", links).

Funções: `buscar_restaurantes`, `buscar_prato`, `ver_restaurante`, `ver_promocoes`, `entrar_na_fila`, `reservar_mesa`, `ativar_promocao`. Os filtros de valores fixos (culinária, bairro, comodidades, ambiente, benefício, tag, modo) são listas fechadas: o Gemini só escolhe opções que existem.

**Busca por prato:** `buscar_prato` procura no nome, descrição, ingredientes e tags dos cardápios de todos os restaurantes (inclusive os enviados por foto). Os filtros exatos cortam (aberto, tempo até o lugar, tag) e a semelhança ordena. Cada prato tem ingredientes, calorias estimadas (sempre ditas como estimativa) e tags de dieta (vegano, sem glúten, sem lactose...) e de estilo (leve, refrescante, picante...). Se o pedido for vago demais ("quero algo bom"), o agente pergunta antes de buscar.

**"O que você pode aproveitar" e "Sobre":** cada restaurante tem `comodidades` (lista fechada: estacionamento gratuito, estacionamento pago, acessibilidade, familiar, cadeirinha infantil, espaço kids, wi-fi, aceita VR, área externa/terraço, aceita pets, música ao vivo), um texto `sobre` (o ambiente) e `ambiente` (tranquilo, animado, intimista, bom para trabalhar, bom para grupos, rápido). Comodidade pedida é **filtro exato** (precisa ter todas); ambiente **ordena** sem cortar; o pedido em texto livre ("lugar tranquilo para trabalhar") desempata por semelhança com o "sobre". O totem mostra o "Sobre a casa".

**Onde a pessoa está:** no celular, o botão "📍 Usar minha localização" pede a localização ao navegador (com permissão; o site publicado é HTTPS, que o navegador exige). Ela é arredondada para cerca de 100 m, usada só na conversa e **não é gravada**. Sem permissão, vale o bairro escolhido. O totem usa a posição do próprio restaurante.

**Tempo de deslocamento:** "a menos de 30 min daqui" usa a OpenRouteService (a pé, carro ou bicicleta). Ela não tem transporte público; para isso vale o link do Google Maps.

**Benefícios iguais aos filtros do app:** Leve 2, pague 1 · Ganhe Cortesia (Doce, Entrada ou Bebida Grátis) · Desconto no Local · Junte selos · Reservas de mesa · Cashback. Cada promoção tem o campo `beneficio`; Cashback é o programa de Giftback do restaurante e Reservas de mesa vem de `aceita_reserva`. O agente filtra com `buscar_restaurantes(beneficio=...)`, então responde "quero um restaurante com cashback hoje". Como no app, cada benefício tem valor e condição: o percentual do cashback, o desconto em reais com consumo mínimo e, em Leve 2 pague 1 e Cortesia, os produtos selecionados (campo `itens`). O agente cita esses valores direto da base e `ativar_promocao` devolve as condições do cupom.

Banco: sem configuração, usa o SQLite local (`dados/comer_fora.sqlite`). Publicado, usa o Supabase (Postgres) pela variável `DATABASE_URL`. O código SQL é o mesmo nos dois.

## Rodar no computador

```bash
pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # e cole a chave do Gemini
streamlit run app.py
```

## Publicar (tudo grátis)

1. **Chave do Gemini:** [aistudio.google.com/apikey](https://aistudio.google.com/apikey) → *Create API key*.
2. **Supabase:** crie um projeto (região São Paulo) → *SQL Editor* → cole `supabase.sql` → *Run*. Depois, botão *Connect* → *Session pooler* → copie a URI e troque `[YOUR-PASSWORD]` pela senha do banco. A URL deve ter um único `@`, logo antes do host. Se a senha tiver `@`, `#` ou `/`, troque por `%40`, `%23` ou `%2F`. Se o banco não conectar, o app continua consultando com os dados do catálogo, não grava nada, mostra um aviso no painel e escreve o erro completo no log (*Manage app*).
3. **OpenRouteService (opcional, para o tempo real de deslocamento):** crie a conta grátis em [openrouteservice.org/dev/#/signup](https://openrouteservice.org/dev/#/signup) (não pede cartão), confirme o e-mail, entre no *Dashboard* e, em *Request a token*, escolha o tipo *Standard* e dê um nome. Copie o token para `ORS_API_KEY` no `secrets.toml`. Sem ele, o app estima o tempo pela distância. Confira no painel os limites diários atuais.

   **LangSmith (opcional, para ver o que o Voltinha faz):** em [smith.langchain.com](https://smith.langchain.com), *Settings* → *API Keys* → *Create API Key*. Copie para `LANGSMITH_API_KEY` (com `LANGSMITH_TRACING = "true"` e `LANGSMITH_PROJECT = "voltinha-ifood"`). Cada mensagem vira um trace com as chamadas ao Gemini e às funções (argumentos, resultado, tempo e erros), em *Tracing* → projeto `voltinha-ifood`. Telefones vão mascarados. Sem a chave, nada é enviado.
4. **GitHub:** suba esta pasta para um repositório (sem o `secrets.toml`).

5. **Streamlit Community Cloud:** [share.streamlit.io](https://share.streamlit.io) → *Create app* → escolha o repositório e `app.py` → *Advanced settings* → *Secrets*: cole o conteúdo de `secrets.toml` com as chaves e a URI.

Dica para a apresentação: ligue **Simular data e hora** na barra lateral para mostrar o restaurante aberto e com fila, mesmo fora do horário.

## Próximos passos (fora deste protótipo)

- **Aviso de mesa pronta por WhatsApp.** É o canal certo para o Brasil e daria um motivo real para o cliente deixar o telefone. Ficou de fora porque a API oficial (WhatsApp Business Platform) exige conta empresarial verificada na Meta, número dedicado, modelos de mensagem aprovados e cobra por conversa iniciada pela empresa. Não cabe num protótipo grátis de 3 dias. O banco já guarda o telefone com consentimento, então é só ligar o envio quando o restaurante clicar em "Chamar próximo".
