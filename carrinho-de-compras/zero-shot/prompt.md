Implemente em Python 3, utilizando programação orientada a objetos e apenas a biblioteca padrão, um sistema de **Carrinho de Compras** em um único arquivo `.py` com os seguintes requisitos funcionais:

1. **Entidades e Gestão de Itens**:
   - Modele produtos com identificador, nome, preço unitário, categoria (por exemplo: `alimentos`, `eletronicos`, `vestuario` e `livros`) e peso em quilogramas.
   - Permita adicionar produtos ao carrinho, atualizar quantidades e remover itens, validando que preços e pesos não sejam negativos e que quantidades sejam inteiros positivos.
   - Calcule o subtotal bruto de todos os itens presentes no carrinho.

2. **Aplicação de Cupons Cumulativos e Exclusivos**:
   - Suporte cupons de desconto do tipo percentual ou valor fixo, com regras opcionais de valor mínimo de compra e categoria elegível.
   - Diferencie cupons **exclusivos** (não podem ser combinados com nenhum outro cupom) de cupons **cumulativos** (podem ser combinados entre si).
   - Impeça aplicação duplicada do mesmo código de cupom, valide conflitos entre cupons exclusivos e cumulativos e garanta que o desconto total nunca ultrapasse o subtotal do carrinho.

3. **Regras de Frete**:
   - Calcule o frete com base no peso total dos itens, na modalidade escolhida (padrão ou expressa) e no valor líquido da compra após descontos.
   - Aplique frete grátis para compras na modalidade padrão acima de um valor mínimo configurado e utilize faixas de peso para o cálculo do frete quando aplicável.

4. **Cálculo de Impostos por Categoria de Produto**:
   - Defina alíquotas distintas por categoria de produto (incluindo isenção tributária para `livros`).
   - Calcule os impostos de forma discriminada por categoria, considerando proporcionalmente os descontos aplicados aos itens tributáveis.

5. **Resumo da Compra**:
   - Forneça um método que retorne um resumo estruturado contendo itens, subtotal bruto, descontos discriminados, impostos por categoria, valor do frete e total final da compra.

Forneça apenas o código-fonte completo em Python 3 dentro de um único bloco de código.
