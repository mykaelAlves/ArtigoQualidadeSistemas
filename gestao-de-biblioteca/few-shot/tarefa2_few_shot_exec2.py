"""Sistema de gestão de biblioteca."""

from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum


class PerfilUsuario(Enum):
    """Perfis de usuários cadastrados na biblioteca."""

    ESTUDANTE = "estudante"
    PROFESSOR = "professor"
    COMUNIDADE = "comunidade"


class StatusReserva(Enum):
    """Estados possíveis de uma reserva na fila."""

    ATIVA = "ativa"
    ATENDIDA = "atendida"
    CANCELADA = "cancelada"


@dataclass(frozen=True)
class RegraPerfil:
    """Define limites de empréstimo e prazo padrão para um perfil."""

    limite_emprestimos: int
    prazo_dias: int


@dataclass(frozen=True)
class FaixaMulta:
    """Faixa progressiva de multa diária por dias de atraso."""

    ate_dia: int | None
    valor_diario: float


REGRAS_PERFIL_PADRAO: dict[PerfilUsuario, RegraPerfil] = {
    PerfilUsuario.ESTUDANTE: RegraPerfil(limite_emprestimos=3, prazo_dias=14),
    PerfilUsuario.PROFESSOR: RegraPerfil(limite_emprestimos=5, prazo_dias=30),
    PerfilUsuario.COMUNIDADE: RegraPerfil(limite_emprestimos=2, prazo_dias=7),
}

FAIXAS_MULTA_PADRAO: tuple[FaixaMulta, ...] = (
    FaixaMulta(ate_dia=5, valor_diario=1.50),
    FaixaMulta(ate_dia=15, valor_diario=3.00),
    FaixaMulta(ate_dia=None, valor_diario=5.00),
)

TETO_MULTA_PADRAO = 100.0
LIMITE_MULTA_BLOQUEIO_PADRAO = 0.0


class ErroBiblioteca(Exception):
    """Exceção base para erros de regra de negócio da biblioteca."""


class CadastroDuplicadoError(ErroBiblioteca):
    """Lançada ao tentar cadastrar livro ou usuário já existente."""


class RegistroNaoEncontradoError(ErroBiblioteca):
    """Lançada quando um livro, usuário, empréstimo ou reserva não existe."""


class ExemplarIndisponivelError(ErroBiblioteca):
    """Lançada quando não há exemplares disponíveis para empréstimo."""


class LimiteEmprestimosError(ErroBiblioteca):
    """Lançada quando o usuário atinge o limite de empréstimos do perfil."""


class MultaPendenteError(ErroBiblioteca):
    """Lançada quando multas pendentes impedem novos empréstimos."""


class ReservaInvalidaError(ErroBiblioteca):
    """Lançada quando uma operação de reserva viola as regras da fila."""


class OperacaoInvalidaError(ErroBiblioteca):
    """Lançada quando uma operação não é permitida no estado atual."""


@dataclass(frozen=True)
class DadosLivro:
    """Dados de entrada para cadastro de um novo livro."""

    isbn: str
    titulo: str
    autor: str
    ano_publicacao: int
    quantidade_exemplares: int


@dataclass(frozen=True)
class DadosUsuario:
    """Dados de entrada para cadastro de um novo usuário."""

    identificador: str
    nome: str
    perfil: PerfilUsuario


@dataclass(frozen=True)
class PagamentoMulta:
    """Comprovante de quitação total ou parcial de multas pendentes."""

    id_usuario: str
    valor_pago: float
    saldo_restante: float
    data_pagamento: date


@dataclass
class Livro:
    """Representa um título cadastrado no acervo da biblioteca."""

    isbn: str
    titulo: str
    autor: str
    ano_publicacao: int
    total_exemplares: int
    exemplares_disponiveis: int

    @property
    def disponivel(self) -> bool:
        """Indica se há pelo menos um exemplar físico disponível."""
        return self.exemplares_disponiveis > 0


@dataclass
class Usuario:
    """Representa um usuário habilitado a realizar empréstimos e reservas."""

    identificador: str
    nome: str
    perfil: PerfilUsuario
    multa_pendente: float = 0.0


@dataclass
class Emprestimo:
    """Representa o empréstimo de um exemplar para um usuário."""

    identificador: str
    isbn: str
    id_usuario: str
    data_emprestimo: date
    data_prevista_devolucao: date
    data_devolucao: date | None = None
    multa_aplicada: float = 0.0

    @property
    def ativo(self) -> bool:
        """Indica se o exemplar ainda não foi devolvido."""
        return self.data_devolucao is None

    def dias_atraso(self, referencia: date | None = None) -> int:
        """Calcula a quantidade de dias de atraso na data informada."""
        if self.data_devolucao is not None:
            data_base = self.data_devolucao
        elif isinstance(referencia, datetime):
            data_base = referencia.date()
        else:
            data_base = referencia or date.today()
        return max(0, (data_base - self.data_prevista_devolucao).days)

    def esta_atrasado(self, referencia: date | None = None) -> bool:
        """Verifica se o empréstimo ativo ultrapassou a data prevista."""
        return self.ativo and self.dias_atraso(referencia) > 0


@dataclass
class Reserva:
    """Representa uma solicitação de reserva na fila de um livro."""

    identificador: str
    isbn: str
    id_usuario: str
    solicitada_em: date
    status: StatusReserva = StatusReserva.ATIVA


class Biblioteca:
    """Gerencia acervo, usuários, empréstimos, reservas e multas."""

    def __init__(
        self,
        regras_perfil: dict[PerfilUsuario, RegraPerfil] | None = None,
        faixas_multa: tuple[FaixaMulta, ...] | None = None,
        teto_multa: float | None = TETO_MULTA_PADRAO,
        limite_multa_bloqueio: float = LIMITE_MULTA_BLOQUEIO_PADRAO,
    ) -> None:
        self._regras_perfil = dict(regras_perfil or REGRAS_PERFIL_PADRAO)
        self._faixas_multa = faixas_multa if faixas_multa is not None else FAIXAS_MULTA_PADRAO
        self._validar_configuracao(teto_multa, limite_multa_bloqueio)

        self._teto_multa = teto_multa
        self._limite_multa_bloqueio = round(limite_multa_bloqueio, 2)

        self._livros: dict[str, Livro] = {}
        self._usuarios: dict[str, Usuario] = {}
        self._emprestimos: dict[str, Emprestimo] = {}
        self._reservas_ativas: dict[str, deque[Reserva]] = {}
        self._historico_reservas: list[Reserva] = []
        self._pagamentos_multa: list[PagamentoMulta] = []
        self._sequencia_emprestimos = 0
        self._sequencia_reservas = 0

    def cadastrar_livro(self, dados: DadosLivro) -> Livro:
        """Cadastra um novo livro no acervo validando unicidade de ISBN."""
        isbn_normalizado = self._normalizar_isbn(dados.isbn)
        if isbn_normalizado in self._livros:
            raise CadastroDuplicadoError(f"Livro com ISBN {isbn_normalizado} já cadastrado.")

        titulo = dados.titulo.strip()
        autor = dados.autor.strip()
        if not titulo or not autor:
            raise ValueError("Título e autor são obrigatórios.")
        if dados.ano_publicacao <= 0:
            raise ValueError("O ano de publicação deve ser positivo.")
        if dados.quantidade_exemplares <= 0:
            raise ValueError("A quantidade de exemplares deve ser positiva.")

        livro = Livro(
            isbn=isbn_normalizado,
            titulo=titulo,
            autor=autor,
            ano_publicacao=dados.ano_publicacao,
            total_exemplares=dados.quantidade_exemplares,
            exemplares_disponiveis=dados.quantidade_exemplares,
        )
        self._livros[isbn_normalizado] = livro
        self._reservas_ativas[isbn_normalizado] = deque()
        return livro

    def cadastrar_usuario(self, dados: DadosUsuario) -> Usuario:
        """Cadastra um novo usuário associando-o a um perfil de empréstimo."""
        identificador = self._normalizar_identificador(
            dados.identificador,
            "Identificador do usuário",
        )
        if identificador in self._usuarios:
            raise CadastroDuplicadoError(f"Usuário {identificador} já cadastrado.")

        nome = dados.nome.strip()
        if not nome:
            raise ValueError("O nome do usuário é obrigatório.")
        if dados.perfil not in self._regras_perfil:
            raise ValueError("Perfil de usuário não configurado.")

        usuario = Usuario(
            identificador=identificador,
            nome=nome,
            perfil=dados.perfil,
        )
        self._usuarios[identificador] = usuario
        return usuario

    def consultar_por_isbn(self, isbn: str) -> Livro | None:
        """Busca um livro pelo ISBN normalizado."""
        isbn_normalizado = self._normalizar_isbn(isbn)
        return self._livros.get(isbn_normalizado)

    def consultar_por_titulo(self, titulo: str) -> list[Livro]:
        """Retorna os livros cujo título contém o termo informado."""
        termo = titulo.strip().casefold()
        if not termo:
            return []
        return [livro for livro in self._livros.values() if termo in livro.titulo.casefold()]

    def consultar_por_autor(self, autor: str) -> list[Livro]:
        """Retorna os livros cujo autor contém o termo informado."""
        termo = autor.strip().casefold()
        if not termo:
            return []
        return [livro for livro in self._livros.values() if termo in livro.autor.casefold()]

    def consultar_usuario(self, id_usuario: str) -> Usuario | None:
        """Busca um usuário pelo seu identificador."""
        identificador = self._normalizar_identificador(id_usuario, "Identificador do usuário")
        return self._usuarios.get(identificador)

    def registrar_emprestimo(
        self,
        isbn: str,
        id_usuario: str,
        data_emprestimo: date | None = None,
    ) -> Emprestimo:
        """Registra um empréstimo validando perfil, multas, estoque e fila de reservas."""
        isbn_normalizado = self._normalizar_isbn(isbn)
        usuario_limpo = self._normalizar_identificador(id_usuario, "Identificador do usuário")
        data_ref = self._normalizar_data(data_emprestimo)

        livro = self._obter_livro(isbn_normalizado)
        usuario = self._obter_usuario(usuario_limpo)

        if usuario.multa_pendente > self._limite_multa_bloqueio:
            raise MultaPendenteError(
                f"Usuário {usuario.identificador} possui multa pendente de "
                f"R$ {usuario.multa_pendente:.2f}."
            )

        regra = self._regras_perfil[usuario.perfil]
        ativos = self.listar_emprestimos_ativos(usuario.identificador)
        if len(ativos) >= regra.limite_emprestimos:
            raise LimiteEmprestimosError(
                f"Usuário {usuario.identificador} atingiu o limite de "
                f"{regra.limite_emprestimos} empréstimo(s) simultâneo(s)."
            )

        if not livro.disponivel:
            raise ExemplarIndisponivelError(
                f"Não há exemplares disponíveis para o ISBN {livro.isbn}."
            )

        fila = self._reservas_ativas[livro.isbn]
        if fila:
            if fila[0].id_usuario == usuario.identificador:
                reserva_atendida = fila.popleft()
                reserva_atendida.status = StatusReserva.ATENDIDA
            elif livro.exemplares_disponiveis <= len(fila):
                raise ReservaInvalidaError(
                    f"Exemplar reservado com prioridade para {fila[0].id_usuario}."
                )

        livro.exemplares_disponiveis -= 1
        self._sequencia_emprestimos += 1
        emprestimo = Emprestimo(
            identificador=f"EMP-{self._sequencia_emprestimos:04d}",
            isbn=livro.isbn,
            id_usuario=usuario.identificador,
            data_emprestimo=data_ref,
            data_prevista_devolucao=data_ref + timedelta(days=regra.prazo_dias),
        )
        self._emprestimos[emprestimo.identificador] = emprestimo
        return emprestimo

    def registrar_devolucao(
        self,
        id_emprestimo: str,
        data_devolucao: date | None = None,
    ) -> Emprestimo:
        """Encerra um empréstimo ativo, atualiza o estoque e aplica multa por atraso."""
        identificador = self._normalizar_identificador(
            id_emprestimo,
            "Identificador do empréstimo",
        )
        emprestimo = self._obter_emprestimo(identificador)
        if not emprestimo.ativo:
            raise OperacaoInvalidaError(f"Empréstimo {identificador} já foi encerrado.")

        data_ref = self._normalizar_data(data_devolucao)
        if data_ref < emprestimo.data_emprestimo:
            raise ValueError("A data de devolução não pode ser anterior ao empréstimo.")

        dias_atraso = max(0, (data_ref - emprestimo.data_prevista_devolucao).days)
        multa = self._calcular_multa(dias_atraso)

        emprestimo.data_devolucao = data_ref
        emprestimo.multa_aplicada = multa

        livro = self._obter_livro(emprestimo.isbn)
        livro.exemplares_disponiveis += 1

        if multa > 0:
            usuario = self._obter_usuario(emprestimo.id_usuario)
            usuario.multa_pendente = round(usuario.multa_pendente + multa, 2)

        return emprestimo

    def reservar_livro(
        self,
        isbn: str,
        id_usuario: str,
        data_reserva: date | None = None,
    ) -> Reserva:
        """Insere o usuário no final da fila de reserva (FIFO) de um livro indisponível."""
        isbn_normalizado = self._normalizar_isbn(isbn)
        usuario_limpo = self._normalizar_identificador(id_usuario, "Identificador do usuário")
        data_ref = self._normalizar_data(data_reserva)

        livro = self._obter_livro(isbn_normalizado)
        usuario = self._obter_usuario(usuario_limpo)

        if self._usuario_possui_emprestimo_ativo(livro.isbn, usuario.identificador):
            raise ReservaInvalidaError(
                f"Usuário {usuario.identificador} já possui exemplar do ISBN {livro.isbn}."
            )

        fila = self._reservas_ativas[livro.isbn]
        if any(reserva.id_usuario == usuario.identificador for reserva in fila):
            raise ReservaInvalidaError(
                f"Usuário {usuario.identificador} já possui reserva ativa para o ISBN {livro.isbn}."
            )

        if livro.exemplares_disponiveis > len(fila):
            raise ReservaInvalidaError(
                "Não é possível reservar: há exemplares disponíveis para empréstimo imediato."
            )

        self._sequencia_reservas += 1
        reserva = Reserva(
            identificador=f"RES-{self._sequencia_reservas:04d}",
            isbn=livro.isbn,
            id_usuario=usuario.identificador,
            solicitada_em=data_ref,
        )
        fila.append(reserva)
        self._historico_reservas.append(reserva)
        return reserva

    def cancelar_reserva(self, isbn: str, id_usuario: str) -> Reserva:
        """Cancela a reserva ativa de um usuário mantendo a ordem dos demais."""
        isbn_normalizado = self._normalizar_isbn(isbn)
        usuario_limpo = self._normalizar_identificador(id_usuario, "Identificador do usuário")

        self._obter_livro(isbn_normalizado)
        self._obter_usuario(usuario_limpo)

        fila = self._reservas_ativas[isbn_normalizado]
        reserva_alvo = next(
            (reserva for reserva in fila if reserva.id_usuario == usuario_limpo),
            None,
        )
        if reserva_alvo is None:
            raise RegistroNaoEncontradoError(
                f"Reserva ativa não encontrada para usuário {usuario_limpo} no ISBN {isbn_normalizado}."
            )

        fila.remove(reserva_alvo)
        reserva_alvo.status = StatusReserva.CANCELADA
        return reserva_alvo

    def consultar_fila_reservas(self, isbn: str) -> list[Reserva]:
        """Retorna a fila atual de reservas do livro em ordem de chegada."""
        isbn_normalizado = self._normalizar_isbn(isbn)
        self._obter_livro(isbn_normalizado)
        return list(self._reservas_ativas[isbn_normalizado])

    def listar_emprestimos_ativos(self, id_usuario: str | None = None) -> list[Emprestimo]:
        """Lista empréstimos em aberto, filtrando opcionalmente por usuário."""
        if id_usuario is not None:
            usuario_limpo = self._normalizar_identificador(id_usuario, "Identificador do usuário")
            self._obter_usuario(usuario_limpo)
            return [
                emp
                for emp in self._emprestimos.values()
                if emp.ativo and emp.id_usuario == usuario_limpo
            ]
        return [emp for emp in self._emprestimos.values() if emp.ativo]

    def calcular_multa_prevista(
        self,
        id_emprestimo: str,
        referencia: date | None = None,
    ) -> float:
        """Calcula a multa acumulada até a data de referência para um empréstimo."""
        identificador = self._normalizar_identificador(
            id_emprestimo,
            "Identificador do empréstimo",
        )
        emprestimo = self._obter_emprestimo(identificador)
        return self._calcular_multa(emprestimo.dias_atraso(referencia))

    def consultar_multa(self, id_usuario: str) -> float:
        """Retorna o total de multas pendentes no cadastro do usuário."""
        usuario_limpo = self._normalizar_identificador(id_usuario, "Identificador do usuário")
        return self._obter_usuario(usuario_limpo).multa_pendente

    def quitar_multa(
        self,
        id_usuario: str,
        valor: float | None = None,
        data_pagamento: date | None = None,
    ) -> PagamentoMulta:
        """Quita total ou parcialmente o saldo de multas pendentes de um usuário."""
        usuario_limpo = self._normalizar_identificador(id_usuario, "Identificador do usuário")
        usuario = self._obter_usuario(usuario_limpo)

        if usuario.multa_pendente <= 0.0:
            raise OperacaoInvalidaError(
                f"Usuário {usuario.identificador} não possui multas pendentes."
            )

        if valor is None:
            valor_pago = usuario.multa_pendente
        else:
            if valor <= 0:
                raise ValueError("O valor do pagamento deve ser positivo.")
            valor_pago = round(valor, 2)
            if valor_pago <= 0:
                raise ValueError("O valor do pagamento deve ser positivo.")
            if valor_pago > usuario.multa_pendente:
                raise ValueError("O valor informado excede o saldo de multas pendentes.")

        usuario.multa_pendente = round(usuario.multa_pendente - valor_pago, 2)
        pagamento = PagamentoMulta(
            id_usuario=usuario.identificador,
            valor_pago=valor_pago,
            saldo_restante=usuario.multa_pendente,
            data_pagamento=self._normalizar_data(data_pagamento),
        )
        self._pagamentos_multa.append(pagamento)
        return pagamento

    def _validar_configuracao(
        self,
        teto_multa: float | None,
        limite_multa_bloqueio: float,
    ) -> None:
        """Valida regras de perfil, faixas progressivas e limites financeiros."""
        if not self._regras_perfil:
            raise ValueError("É necessário configurar ao menos um perfil de usuário.")
        for regra in self._regras_perfil.values():
            if regra.limite_emprestimos <= 0 or regra.prazo_dias <= 0:
                raise ValueError("Limite de empréstimos e prazo devem ser positivos.")

        if not self._faixas_multa:
            raise ValueError("É necessário informar ao menos uma faixa de multa.")

        dia_anterior = 0
        for indice, faixa in enumerate(self._faixas_multa):
            if faixa.valor_diario < 0:
                raise ValueError("O valor diário da multa não pode ser negativo.")
            if faixa.ate_dia is None:
                if indice != len(self._faixas_multa) - 1:
                    raise ValueError("Apenas a última faixa pode não ter limite superior.")
            else:
                if faixa.ate_dia <= dia_anterior:
                    raise ValueError("Os limites das faixas devem ser estritamente crescentes.")
                dia_anterior = faixa.ate_dia

        if teto_multa is not None and teto_multa < 0:
            raise ValueError("O teto máximo de multa não pode ser negativo.")
        if limite_multa_bloqueio < 0:
            raise ValueError("O limite de multa para bloqueio não pode ser negativo.")

    def _calcular_multa(self, dias_atraso: int) -> float:
        """Calcula a multa progressiva aplicando faixas diárias crescentes e teto."""
        if dias_atraso <= 0:
            return 0.0

        total = 0.0
        dia_anterior = 0
        for faixa in self._faixas_multa:
            if dias_atraso <= dia_anterior:
                break
            limite_superior = dias_atraso if faixa.ate_dia is None else min(dias_atraso, faixa.ate_dia)
            dias_na_faixa = max(0, limite_superior - dia_anterior)
            total += dias_na_faixa * faixa.valor_diario
            if faixa.ate_dia is None:
                break
            dia_anterior = faixa.ate_dia

        if self._teto_multa is not None:
            total = min(total, self._teto_multa)
        return round(total, 2)

    def _usuario_possui_emprestimo_ativo(self, isbn: str, id_usuario: str) -> bool:
        """Verifica se o usuário possui empréstimo em aberto do livro informado."""
        return any(
            emp.ativo and emp.isbn == isbn and emp.id_usuario == id_usuario
            for emp in self._emprestimos.values()
        )

    def _normalizar_isbn(self, isbn: str) -> str:
        """Padroniza e valida o formato básico do ISBN."""
        isbn_limpo = isbn.strip().replace("-", "").replace(" ", "").upper()
        if not isbn_limpo:
            raise ValueError("ISBN inválido.")
        return isbn_limpo

    def _normalizar_identificador(self, valor: str, nome_campo: str) -> str:
        """Remove espaços extras e garante que o identificador não esteja vazio."""
        limpo = valor.strip()
        if not limpo:
            raise ValueError(f"{nome_campo} é obrigatório.")
        return limpo

    def _normalizar_data(self, valor: date | None) -> date:
        """Converte valores opcionais ou datetime para date."""
        if valor is None:
            return date.today()
        if isinstance(valor, datetime):
            return valor.date()
        return valor

    def _obter_livro(self, isbn: str) -> Livro:
        """Retorna um livro cadastrado ou lança RegistroNaoEncontradoError."""
        livro = self._livros.get(isbn)
        if livro is None:
            raise RegistroNaoEncontradoError(f"Livro com ISBN {isbn} não encontrado.")
        return livro

    def _obter_usuario(self, id_usuario: str) -> Usuario:
        """Retorna um usuário cadastrado ou lança RegistroNaoEncontradoError."""
        usuario = self._usuarios.get(id_usuario)
        if usuario is None:
            raise RegistroNaoEncontradoError(f"Usuário {id_usuario} não encontrado.")
        return usuario

    def _obter_emprestimo(self, id_emprestimo: str) -> Emprestimo:
        """Retorna um empréstimo registrado ou lança RegistroNaoEncontradoError."""
        emprestimo = self._emprestimos.get(id_emprestimo)
        if emprestimo is None:
            raise RegistroNaoEncontradoError(f"Empréstimo {id_emprestimo} não encontrado.")
        return emprestimo
