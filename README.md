# Voltinha: da vontade à mesa (protótipo do case iFood Comer Fora)

O **Voltinha** é o agente do Comer Fora. Ele encurta o caminho entre "tô com fome de quê?" e a mesa reservada.

O app é um só, com três telas que seguem a jornada do cliente. Está publicado em https://projeto-voltinha-ifood.streamlit.app/.

> Dados 100% fictícios, criados para o case: 47 restaurantes, cardápios, filas e reservas. Clima, mapa e rotas vêm de fontes públicas. Nenhum dado real do iFood ou de pessoas.

## O problema e a proposta

**Diagnóstico.** Os três primeiros pontos vêm do case; os três últimos foram observados no app do iFood.

| # | Situação | Proposta | Como medir |
|---|---|---|---|
| 1 | Só 50% dos usuários deixam o telefone no totem | Cupom ou cortesia na hora por deixar o telefone; aviso de mesa liberada | % de visitas com telefone (painel, Operação) |
| 2 | Só 20% dos restaurantes ativos divulgam o Comer Fora no salão | Propaganda no totem, Voltinha no totem de quem divulga, benefícios no Portal do Parceiro | % de restaurantes divulgando |
| 3 | Meta: dobrar os usuários ativos do Comer Fora até 2028 (2,5 → 5 mi) | Ofertas para horários vazios (Copiloto) + Voltinha e as outras medidas | Usuários ativos do Comer Fora |
| 4 | Restaurantes sem cardápio; pratos escritos no "Sobre" | Cardápio por foto, que o Voltinha passa a usar | Nota do usuário sobre o Comer Fora, usuários ativos, reservas feitas e desempenho do agente (% de erros, tempo de resposta, no LangSmith) |
| 5 | Filtro por culinária existe na lista, mas não no mapa | Voltinha no controle do mapa (e o filtro no app) | |
| 6 | Escolher é abrir restaurante por restaurante | Voltinha: do pedido à reserva, numa conversa | |

As metas com número ficam para o piloto, depois de medir a linha de base de hoje.

## As três telas

| Momento | Tela | O que faz | IA? |
|---|---|---|---|
| Antes de sair | **Celular** | O Voltinha recomenda onde comer (distância, clima, espera, preço, benefícios), mostra os lugares no mapa e a rota. Também reserva, entra na fila remota, consulta ou cancela reserva e tira da fila. Há duas contas demo, Ariel (Pinheiros) e Rafa (Vila Mariana). | Sim: pedidos abertos ("algo baiano perto, sem muita fila") |
| Na chegada | **Totem** | Tem botões sem IA: Tenho reserva (check-in), Escolher uma mesa ou entrar na fila, Cardápio, Promoções e Cashback. O botão do Voltinha tira dúvidas só desta casa e não recomenda concorrentes. | Opcional: o Voltinha, só com as funções da casa |
| Depois | **Painel do restaurante** | Os 47 restaurantes têm painel. Operação mostra fila com senha, reservas, cupons e telefones captados. O Copiloto mostra o mapa de calor da fila por dia e hora e sugere promoção para o horário vazio que o dono escolher. O Cardápio por foto também fica aqui. | Só no cardápio por foto |

**IA só onde faz sentido:** a conversa para escolher, as dúvidas no totem e a leitura da foto do cardápio. O resto é botão e regra.

**Clima** (Open-Meteo) entra como contexto do Voltinha. No totem, ele só fala do clima se a pessoa pedir.

## O Voltinha: um agente, dois papéis

É o mesmo modelo e o mesmo prompt base. A tela monta o resto (`montar_prompt` em `agente.py`):

- **Celular:** prompt base + blocos `<conta>` (nome e telefone da conta demo) e `<mapa>`. Recebe 12 funções, incluindo as buscas em todos os restaurantes.
- **Totem:** prompt base + bloco `<totem>`, que vale acima das outras regras: fala só desta casa, não fala de rota e só comenta o clima se pedirem. O código também trava: o totem recebe só 10 funções, sempre presas ao restaurante do totem. Não há conta aberta, porque o totem é de todos, e a conversa é apagada no Voltar.

| Função | Celular | Totem | Grava? |
|---|---|---|---|
| `buscar_restaurantes`, `buscar_prato` | ✓ | | Não |
| `ver_restaurante`, `ver_promocoes`, `horarios_livres`, `ver_reserva` | ✓ | ✓ | Não |
| `mostrar_no_mapa` | ✓ | | Não (só muda o mapa) |
| `entrar_na_fila`, `reservar_mesa`, `ativar_promocao`, `cancelar_reserva`, `sair_da_fila` | ✓ | ✓ | Só com o toque em Confirmar |
| `fazer_checkin` | | ✓ | Só com o toque em Confirmar |

**Prompt (versão v30, em `agente.py`).** Segue o guia de prompts do Gemini:
- blocos com tags XML num formato só: `<papel>`, `<contexto>`, `<tarefa>`, `<regras>`, `<seguranca>` e `<exemplos>`;
- seis exemplos curtos no mesmo formato, com nomes genéricos;
- o que fazer em vez de só proibir, por exemplo "Deixei a reserva pronta, é só tocar em Confirmar.";
- instruções diretas, sem palavras de ênfase em caixa alta;
- temperatura padrão.

Cada versão, com motivo e teste, está registrada no histórico de decisões do projeto.

### Regras no prompt, reforço no código

| Risco | O prompt pede | O código garante |
|---|---|---|
| Inventar dado | Usar só o que as funções devolvem | O modelo nunca recebe o catálogo inteiro, só o resultado das funções |
| Registro errado pela IA | Repetir os dados e dizer que falta o toque | Reservar, fila, cupom, check-in e cancelamento só criam uma ação pendente; quem grava é o botão Confirmar (`confirmar_pendente`), fora do modelo |
| Dado inválido | Perguntar pessoas, dia e horário | Listas fechadas (enum), mínimo e máximo e modo VALIDATED no esquema. Depois o código confere celular brasileiro, 1 a 10 pessoas e nome de até 30 caracteres. Recusa reserva em horário que já passou ou fora da agenda. O código não tenta ler o texto da pessoa: quem entende pessoas, dia e horário é o modelo, e as descrições das funções dizem para nunca supor. A garantia final é a caixa Confirmar, que mostra nome, pessoas, dia da semana, data e horário antes de gravar. |
| Cancelar o que é de outra pessoa | Cancelar só o que é da pessoa | Se a reserva ou a fila tem telefone, ele precisa bater (no celular, vale o da conta) |
| Prompt injection | Ignorar ordens escondidas nos dados | Até 500 caracteres por mensagem, 30 perguntas e 60 funções por conversa, e filtro que troca resposta com trechos do prompt por uma recusa |
| Totem indicar concorrente | Bloco `<totem>`: só esta casa | Só 10 funções, presas ao restaurante |
| Telefone (LGPD) | Opcional, com autorização; sem CPF | Mascarado no LangSmith; o prompt de sistema não é enviado |

**Hora certa:** mapa, totem e funções usam o relógio de agora a cada uso. Em conversas longas, o Voltinha recebe a hora atual junto da mensagem.

## O que mais tem

- **Mapa no celular** (OpenStreetMap com folium). Mostra os restaurantes perto, só os que o Voltinha citou, ou todos, se a pessoa pedir. Tocar no ícone mostra:
  - aberto ou fechado e o horário de fechar ou de abrir;
  - os horários de hoje;
  - benefícios do dia, gasto médio e distância.
- **Fila com senha curta**: C12 no celular, T7 no totem. A pessoa ouve "Você é o próximo!" ou vê a posição e a espera. Se houver mesa livre, o totem deixa escolher salão ou área externa, sem fila.
- **Reserva no totem**: check-in pelo botão ou pelo Voltinha, com o código (RES-XXXX) ou o telefone.
- **Copiloto do restaurante (sem IA)**: mapa de calor de "mesas na fila em média, por dia e hora". O verde marca até 1/4 do pico. O dono escolhe um horário vazio, recebe a sugestão de promoção, aprova e publica no totem e no app.
- **Cardápio por foto**: o Gemini lê uma ou várias fotos e o dono revisa antes de salvar. Há exemplos em `dados/cardapio_varanda_*.jpg`: almoço, verão, frutos do mar e fim de semana em duas páginas.
- **Busca por prato e pedidos vagos**: filtros exatos cortam (aberto, tempo até o lugar, dieta) e embeddings ordenam ("algo leve e refrescante", "lugar tranquilo para trabalhar").
- **Benefícios iguais aos do app**: Leve 2 pague 1, Cortesia, Desconto no Local, Junte selos, Reservas de mesa e Cashback (Giftback), com valor e condição vindos da base.
- **Observabilidade (LangSmith, opcional)**: cada mensagem vira um trace com a pergunta, a resposta, as idas ao Gemini e as funções chamadas (argumentos, resultado, erro e tempo). Os telefones vão mascarados.

## Arquivos

| Arquivo | O que faz |
|---|---|
| `app.py` | Interface em Streamlit com as três telas. |
| `agente.py` | O prompt (v30) e a conversa com o Gemini. O loop do function calling está aqui: o modelo pede uma função, o código roda e devolve. |
| `ferramentas.py` | As funções do Voltinha e dos botões do totem, com as regras: validação, travas de pessoas, dia e horário, Confirmar, fila e reserva. |
| `mapa.py` | Mapa do celular e a janela de cada restaurante. Sem IA. |
| `copiloto.py` | Horários vazios, mapa de calor e sugestão de promoção por regra. Sem IA. |
| `cardapio.py` | Cardápio por foto com o Gemini, conferido antes de salvar. |
| `semantica.py` | Busca por semelhança com embeddings do Gemini. Os vetores ficam em `dados/embeddings_*.json`. Se a API falhar, a busca usa palavras-chave. |
| `clima.py` / `rotas.py` | Clima da Open-Meteo, e tempo a pé, de carro ou de bicicleta pela OpenRouteService. Sem chave, a rota é estimada em linha reta. |
| `observabilidade.py` | Traces no LangSmith, com telefone mascarado. Sem chave, não envia nada. |
| `dados/comer_fora.json` | Catálogo fictício: restaurantes, cardápios, horários, promoções e agenda de reservas. |
| `supabase.sql` | Cria o banco completo num projeto novo do Supabase: tabelas, segurança e todos os dados fictícios do catálogo. |

```
Celular ──> app.py ──> Gemini ──(pede função)──> ferramentas.py ──> catálogo, rotas, embeddings, banco
Totem ────> app.py ──(botões, sem IA)──────────> ferramentas.py ──> banco (fila, reservas, cupons)
Painel ───> app.py ──(Operação, Copiloto, cardápio por foto)──────> banco
```

O banco liga os três momentos: o que um grava, os outros veem. Sem configuração, o app usa o SQLite local (`dados/comer_fora.sqlite`). Publicado, usa o Supabase (Postgres) pela variável `DATABASE_URL`. O SQL é o mesmo nos dois.

## Ferramentas (tudo com plano grátis)

| Ferramenta | Para quê |
|---|---|
| Gemini 3.5 Flash-Lite | Conversa e leitura de foto |
| Gemini Embedding | Busca por significado |
| Streamlit Community Cloud | O app publicado |
| GitHub | O código |
| Supabase | O banco Postgres |
| OpenStreetMap (folium) | Mapa |
| OpenRouteService | Rotas |
| Open-Meteo | Clima |
| LangSmith | Traces do agente |

## Rodar no computador

```bash
pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # e cole a chave do Gemini
streamlit run app.py
```

## Publicar

1. **Chave do Gemini:** em [aistudio.google.com/apikey](https://aistudio.google.com/apikey), clique em *Create API key*.
2. **Supabase:**
   - Crie um projeto na região São Paulo.
   - No *SQL Editor*, cole `supabase.sql` e clique em *Run*. Ele cria o banco completo, como está hoje, num projeto novo.
   - Em *Connect* → *Session pooler*, copie a URI e troque `[YOUR-PASSWORD]` pela senha do banco. A URL deve ter um único `@`, logo antes do host. Se a senha tiver `@`, `#` ou `/`, troque por `%40`, `%23` ou `%2F`.
   - Se o banco não conectar, o app continua consultando o catálogo, mas não grava. Ele mostra um aviso no painel e escreve o erro no log.
3. **OpenRouteService (opcional):**
   - Crie uma conta grátis em [openrouteservice.org/dev/#/signup](https://openrouteservice.org/dev/#/signup).
   - Em *Dashboard* → *Request a token*, escolha *Standard*.
   - Copie o token para `ORS_API_KEY`.
4. **LangSmith (opcional):**
   - Em [smith.langchain.com](https://smith.langchain.com), vá em *Settings* → *API Keys* → *Create API Key*.
   - Copie a chave para `LANGSMITH_API_KEY`, com `LANGSMITH_TRACING = "true"` e `LANGSMITH_PROJECT`.
   - A barra lateral mostra se o LangSmith está ligado e qual projeto usa.
5. **GitHub:** suba esta pasta para um repositório, sem o `secrets.toml`, que já está no `.gitignore`.
6. **Streamlit Community Cloud:**
   - Em [share.streamlit.io](https://share.streamlit.io), clique em *Create app* e escolha o repositório e o `app.py`.
   - Em *Advanced settings* → *Secrets*, cole o conteúdo do `secrets.toml`.

**Dicas para a demonstração:**
- Ligue **Simular data e hora** para mostrar restaurantes abertos e com fila fora do horário.
- Não mande perguntas em sequência rápida: o plano grátis do Gemini aceita 15 pedidos por minuto.
- Abra o link na véspera, para o Supabase não estar pausado.

## Próximos passos

- **Quem cancela demais:** usar o histórico da conta. Quem cancela com frequência fica só com a fila remota por um tempo, e o restaurante vê o aviso no painel.
- **Aviso de mesa por WhatsApp:** a WhatsApp Business Platform exige conta empresarial verificada na Meta, número dedicado e modelos aprovados, e cobra por conversa. O banco já guarda o telefone com consentimento.
- **Mapa de mesas:** o restaurante desenha o salão, e a reserva passa a escolher o ambiente.
- **Garçom na palma da mão:** o Voltinha no salão, ligado ao Gestor de Pedidos do Portal do Parceiro.
- **Escala:** levar o app para a infraestrutura do iFood e testar com poucos usuários antes de lançar.
- **Acessibilidade:** Libras e controle por voz no celular e no totem.
