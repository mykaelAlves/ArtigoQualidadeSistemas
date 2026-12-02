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

Antes de escrever o código final, pense passo a passo e apresente explicitamente suas etapas intermediárias de raciocínio seguindo a sequência abaixo:

1. **Análise do Domínio e Entidades**: Liste as entidades principais, seus atributos, enumerações necessárias e como as classes se relacionam.
2. **Mapeamento das Regras de Negócio e Casos de Borda**: Detalhe todas as regras, cálculos, restrições, transições ou políticas envolvidas e os cenários de erro que precisam ser tratados.
3. **Planejamento da Estrutura e Modularização**: Defina quais responsabilidades pertencem a cada classe e como dividir operações complexas em métodos menores e bem delimitados.
4. **Contratos e Tratamento de Exceções**: Especifique as exceções personalizadas, validações de entrada e formatos de retorno de cada operação pública.
5. **Código-Fonte Final**: Somente após concluir todas as etapas de raciocínio acima, apresente o código-fonte completo em Python 3 dentro de um único bloco de código `python`.
