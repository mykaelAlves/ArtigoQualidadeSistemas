Implemente em Python 3, utilizando programação orientada a objetos e apenas a biblioteca padrão, um sistema de **Analisador de Logs/Vendas (CSV)** em um único arquivo `.py` com os seguintes requisitos funcionais:

1. **Leitura de Dados CSV com Tratamento de Entradas Inválidas**:
   - Permita carregar registros de vendas a partir de um arquivo CSV em disco ou de conteúdo textual CSV em memória (usando o módulo `csv`), contendo campos como identificador da transação, data/hora, produto, categoria, quantidade, preço unitário, região e status da venda.
   - Trate de forma resiliente linhas corrompidas ou inválidas (colunas faltantes/extras, datas em formato inválido, valores numéricos não conversíveis ou negativos/zero, campos obrigatórios vazios ou status desconhecidos).
   - Não interrompa a leitura ao encontrar erros: descarte apenas as entradas inválidas e registre cada falha em uma estrutura de erros contendo número da linha, dados brutos e motivo da rejeição.

2. **Filtragem por Período e Critérios**:
   - Permita filtrar os registros válidos por intervalo de datas (`data_inicio` e/ou `data_fim` opcionais), bem como por filtros opcionais de categoria, região ou status.

3. **Agregação de Métricas**:
   - Calcule métricas consolidadas sobre os dados filtrados: receita total, quantidade total de itens vendidos, número de transações válidas e ticket médio.
   - Agregue receita e quantidade vendida por categoria e por região, além de gerar o ranking dos produtos mais vendidos (top-N por receita e/ou quantidade).

4. **Geração de Relatório Estruturado**:
   - Produza um relatório estruturado tanto em formato de dicionário/JSON quanto em representação textual legível, contendo período analisado, métricas gerais, detalhamento por categoria e região, ranking de produtos e sumário da qualidade dos dados (linhas processadas, válidas, inválidas e detalhamento dos erros).

Antes de escrever o código final, pense passo a passo e apresente explicitamente suas etapas intermediárias de raciocínio seguindo a sequência abaixo:

1. **Análise do Domínio e Entidades**: Liste as entidades principais, seus atributos, enumerações necessárias e como as classes se relacionam.
2. **Mapeamento das Regras de Negócio e Casos de Borda**: Detalhe todas as regras, cálculos, restrições, transições ou políticas envolvidas e os cenários de erro que precisam ser tratados.
3. **Planejamento da Estrutura e Modularização**: Defina quais responsabilidades pertencem a cada classe e como dividir operações complexas em métodos menores e bem delimitados.
4. **Contratos e Tratamento de Exceções**: Especifique as exceções personalizadas, validações de entrada e formatos de retorno de cada operação pública.
5. **Código-Fonte Final**: Somente após concluir todas as etapas de raciocínio acima, apresente o código-fonte completo em Python 3 dentro de um único bloco de código `python`.
