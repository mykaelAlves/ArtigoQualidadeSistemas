Implemente em Python 3, utilizando programação orientada a objetos e apenas a biblioteca padrão, um sistema de **Agendamento de Salas/Consultas** em um único arquivo `.py` com os seguintes requisitos funcionais:

1. **Cadastro de Salas e Reservas por Faixa de Horário**:
   - Modele salas/consultórios com identificador, nome, capacidade, recursos disponíveis e horário diário de funcionamento (hora de abertura e fechamento).
   - Permita criar reservas definindo sala, solicitante, data, hora de início, hora de término e número de participantes (opcional).
   - Valide que o horário de início seja anterior ao de término, que a reserva respeite o horário de funcionamento da sala, a duração mínima/máxima permitida e a capacidade da sala.

2. **Detecção Automática de Conflitos**:
   - Detecte e bloqueie automaticamente qualquer tentativa de reserva que sobreponha total ou parcialmente uma reserva ativa na mesma sala e data.
   - Permita reservas imediatamente adjacentes (quando uma termina exatamente no instante em que outra começa).

3. **Política de Cancelamento**:
   - Implemente uma política de cancelamento baseada na antecedência entre o momento da solicitação de cancelamento e o início da reserva (por exemplo: cancelamento sem penalidade com antecedência igual ou superior a 24 horas, cancelamento com penalidade parcial entre 2 horas e 24 horas, e penalidade integral ou bloqueio com menos de 2 horas).
   - Impeça o cancelamento de reservas já canceladas ou já iniciadas/encerradas e libere o horário cancelado para novos agendamentos.

4. **Listagem de Horários Disponíveis**:
   - Forneça um método que liste, em ordem cronológica, todas as faixas de horários livres de uma sala em uma determinada data, considerando o horário de funcionamento, as reservas ativas existentes e uma duração mínima solicitada.

Antes de escrever o código final, pense passo a passo e apresente explicitamente suas etapas intermediárias de raciocínio seguindo a sequência abaixo:

1. **Análise do Domínio e Entidades**: Liste as entidades principais, seus atributos, enumerações necessárias e como as classes se relacionam.
2. **Mapeamento das Regras de Negócio e Casos de Borda**: Detalhe todas as regras, cálculos, restrições, transições ou políticas envolvidas e os cenários de erro que precisam ser tratados.
3. **Planejamento da Estrutura e Modularização**: Defina quais responsabilidades pertencem a cada classe e como dividir operações complexas em métodos menores e bem delimitados.
4. **Contratos e Tratamento de Exceções**: Especifique as exceções personalizadas, validações de entrada e formatos de retorno de cada operação pública.
5. **Código-Fonte Final**: Somente após concluir todas as etapas de raciocínio acima, apresente o código-fonte completo em Python 3 dentro de um único bloco de código `python`.
