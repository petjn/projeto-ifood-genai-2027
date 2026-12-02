"""Modo explicação: o "porquê" de cada função, ligado às dores do case. Aparece só com o interruptor
"💡 Mostrar o porquê" ligado na barra lateral. Texto fixo, sem IA. Números do case (fictícios).

Formato: chave -> (rótulo curto do botão, título, texto).
"""

PORQUES = {
    # ------------------------------------------------------------ celular
    "voltinha": ("Voltinha", "Por que um agente no celular?",
        "75% dos 400 mil restaurantes parceiros só operam com delivery, e o cliente do iFood ainda pensa em pedir, não em sair. "
        "O Voltinha transforma \"tô com fome de quê?\" em um lugar, com rota, espera e benefícios, numa conversa. "
        "Aqui a IA faz sentido: entende o pedido com as palavras da pessoa e junta várias buscas numa resposta."),
    "mapa": ("Mapa", "Por que o mapa acima da conversa?",
        "Escolher onde comer é também ver onde fica. O mapa mostra a pessoa e os restaurantes ao redor; quando o Voltinha "
        "cita lugares, ficam só eles, e um toque no ícone abre preço médio, benefícios de hoje e endereço. "
        "Dá para pedir ao Voltinha (\"mostra todos no mapa\"): ele tem uma função que só muda o mapa. "
        "Usa OpenStreetMap (gratuito) e as coordenadas da base. Não gasta IA: o filtro compara os nomes na resposta, em código."),
    "clima": ("Clima", "Por que o clima?",
        "Chuva ou calor mudam a escolha. Com chuva, o Voltinha prefere lugares bem perto ou perto do metrô; "
        "no calor, área externa e pratos gelados. O clima entra só como contexto da conversa, sem alarmes."),
    "rota": ("Rota", "Por que distância, tempo e rota?",
        "Escolher onde comer é também escolher quanto andar. O Voltinha diz o tempo a pé, de carro ou de bicicleta "
        "e manda o link do mapa. A localização do navegador é opcional e não é gravada; sem ela, usa o bairro."),
    "comodidades": ("Comodidades", "Por que comodidades e ambiente?",
        "Pedidos reais são \"lugar tranquilo para trabalhar\" ou \"com espaço kids e estacionamento\". As comodidades "
        "são os mesmos campos do app (\"O que você pode aproveitar\") e filtram exato; o ambiente e o pedido livre ordenam "
        "por semelhança com o \"Sobre\" de cada casa."),
    "beneficios": ("Benefícios", "Por que falar dos benefícios?",
        "Benefício é o motivo para escolher o Comer Fora em vez de ir direto. O Voltinha cita os de hoje com a condição "
        "exata que vem da base (valor, consumo mínimo, produtos), sem inventar."),
    "fila_remota": ("Fila e reserva", "Por que fila remota e reserva pelo celular?",
        "Esperar em pé na porta é a maior dor de quem sai para comer. Entrando na fila antes de sair de casa, a pessoa "
        "chega e já está na vez: é o caminho para a redução de até 30 min na espera. Onde a casa aceita, dá para reservar."),
    "confirmar": ("Confirmar", "Por que o botão Confirmar?",
        "A IA nunca grava sozinha: fila, reserva e cupom só valem depois do toque em Confirmar. Evita uma reserva errada "
        "por mal-entendido e tira o efeito de quem tenta manipular o agente."),
    # ------------------------------------------------------------ totem
    "totem": ("Totem", "Por que um totem na porta?",
        "Só 20% dos restaurantes ativos divulgam o Comer Fora no salão. O totem é essa divulgação: quem chega vê fila, "
        "reserva, cardápio e benefícios do Comer Fora na porta. Nos primeiros testes, o totem trouxe +15% de faturamento."),
    "sobre": ("Sobre a casa", "Por que \"Sobre a casa\"?",
        "São os mesmos campos do app (\"Sobre\" e \"O que você pode aproveitar\"). Ajudam quem está passando a decidir "
        "entrar: tem espaço kids? É acessível? Aceita VR?"),
    "voltinha_totem": ("Voltinha no totem", "Por que o Voltinha também no totem?",
        "Para quem está passando e quer tirar uma dúvida antes de entrar (\"tem prato sem lactose?\"). Ele fica preso "
        "à casa pelo código e não recomenda concorrentes, porque o totem é do restaurante. A conversa some ao tocar em Voltar."),
    "reserva": ("Tenho reserva", "Por que \"Tenho reserva\"?",
        "São +500 mil reservas de mesa por mês: quem reservou não deveria entrar na fila nem esperar a recepção. "
        "Confirmar a chegada no totem libera a mesa, e o restaurante vê no painel quem chegou."),
    "fila": ("Mesa ou fila", "Por que \"Escolher uma mesa ou entrar na fila\"?",
        "Nem sempre há fila: se ninguém está esperando, o totem manda direto para uma mesa livre (salão ou área externa). "
        "Se há espera, a pessoa entra na fila. Com o telefone, a casa avisa a vez e a pessoa pode dar uma volta em vez de esperar em pé. 50% dos usuários "
        "aceitaram deixar o telefone no totem: é o canal para CRM, cupons e Cashback. Sempre opcional e com consentimento (LGPD)."),
    "cardapio": ("Cardápio", "Por que o cardápio?",
        "Hoje o Comer Fora não mostra cardápio, e alguns restaurantes colocam o cardápio no campo \"Sobre\": é uma falta "
        "que os próprios restaurantes sentem. Para o cliente, saber o que é oferecido e quanto custa, com ingredientes e "
        "restrições, ajuda a decidir. Vem direto da base, sem IA."),
    "promocoes": ("Promoções e Cashback", "Por que promoções e Cashback no totem?",
        "Os benefícios só funcionam se o cliente souber deles na hora. Ativar no próprio telefone guarda o cupom e liga "
        "o cliente ao Giftback do restaurante, que traz a pessoa de volta (a etapa Retorno da jornada)."),
    # ------------------------------------------------------------ painel
    "operacao": ("Operação", "Por que a tela de Operação?",
        "O restaurante vê num lugar só o que veio do celular e do totem. Os números mostram se funcionou: fila remota, "
        "reservas, cupons ativados e telefones captados (referência do case: 50%)."),
    "copiloto": ("Copiloto", "Por que o Copiloto de promoções?",
        "O dono não tem tempo de analisar dados. O Copiloto acha os horários vazios no histórico de fila e sugere uma "
        "promoção para eles. É por regra, sem IA: a conta é simples e precisa ser exata. Nada é publicado sem aprovação."),
    "cardapio_foto": ("Cardápio por foto", "Por que o cardápio por foto?",
        "Digitar o cardápio é a barreira para ele existir no totem. O dono fotografa o de papel, a IA lê pratos e preços, "
        "ele confere e salva. Aqui a IA faz sentido: ler uma imagem."),
}
