Implemente em Python 3, utilizando programação orientada a objetos e apenas a biblioteca padrão, um sistema de **Gestão de Biblioteca** em um único arquivo `.py` com os seguintes requisitos funcionais:

1. **Cadastro de Livros e Usuários**:
   - Permita cadastrar livros (ISBN, título, autor, ano de publicação e quantidade de exemplares), impedindo cadastro duplicado de ISBN e permitindo consultas por ISBN, título ou autor.
   - Permita cadastrar usuários (identificador, nome e perfil — como `estudante`, `professor` e `comunidade`), onde cada perfil define limite distinto de empréstimos simultâneos e prazo padrão em dias.

2. **Controle de Empréstimo e Devolução**:
   - Permita registrar empréstimos validando existência do livro e do usuário, disponibilidade de exemplares, respeito ao limite de empréstimos ativos do perfil e ausência de multas pendentes que bloqueiem novos empréstimos.
   - Registre devoluções com data efetiva, atualizando o estoque disponível e encerrando o empréstimo.

3. **Fila de Reserva**:
   - Quando não houver exemplares disponíveis de um livro, permita inserir usuários em uma fila de reserva em ordem de chegada (FIFO).
   - Impeça que o mesmo usuário reserve o mesmo livro mais de uma vez simultaneamente ou reserve um livro que já esteja emprestado a ele.
   - Ao devolver um exemplar de um livro com reservas ativas, garanta que apenas o primeiro usuário da fila tenha prioridade para efetuar o empréstimo (e permita cancelar reservas).

4. **Cálculo Progressivo de Multa por Atraso**:
   - Calcule multas de forma progressiva conforme a quantidade de dias de atraso na devolução (por exemplo, faixas crescentes de valor diário para os primeiros dias, atrasos intermediários e atrasos longos, com teto máximo opcional).
   - Acumule multas pendentes no cadastro do usuário e forneça funcionalidade para consulta e quitação de multas.

Forneça apenas o código-fonte completo em Python 3 dentro de um único bloco de código.
