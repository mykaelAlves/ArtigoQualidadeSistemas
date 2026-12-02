Implemente em Python 3, utilizando programação orientada a objetos e apenas a biblioteca padrão, um sistema de **Processador de Pedidos e Pagamentos** em um único arquivo `.py` com os seguintes requisitos funcionais:

1. **Estrutura do Pedido e Máquina de Estados**:
   - Modele pedidos com identificador, cliente, lista de itens (produto, quantidade, preço unitário), valor total, estado atual e histórico de transições (estado anterior, novo estado, data/hora e observação).
   - Implemente uma máquina de estados estrita com os estados `CRIADO`, `PAGO`, `ENVIADO` e `CANCELADO`.
   - Permita apenas transições válidas (`CRIADO -> PAGO`, `CRIADO -> CANCELADO`, `PAGO -> ENVIADO` e `PAGO -> CANCELADO`), rejeitando com exceção específica qualquer transição inválida (como enviar pedido não pago ou cancelar pedido já enviado).

2. **Suporte a Diferentes Métodos de Pagamento**:
   - **Cartão de Crédito**: valide dados do cartão (número com verificação de dígitos/Luhn, data de validade, CVV), número de parcelas permitido, valor mínimo por parcela e eventual acréscimo de juros acima de determinado parcelamento.
   - **Pix**: valide o formato da chave Pix (CPF, e-mail, telefone ou chave aleatória), aplique desconto para pagamento à vista e confirme o pagamento instantaneamente gerando código de transação.
   - **Boleto**: gere código de barras/linha digitável e data de vencimento; mantenha o pagamento pendente até a confirmação de compensação, validando se o boleto não está vencido no momento da liquidação.

3. **Operações do Processador**:
   - Permita criar pedidos, iniciar/processar pagamentos (e confirmar compensação no caso de boleto), despachar pedidos pagos com código de rastreamento, cancelar pedidos (acionando lógica de estorno caso o pedido já esteja no estado `PAGO`) e consultar o resumo completo com histórico de estados.

Forneça apenas o código-fonte completo em Python 3 dentro de um único bloco de código.
