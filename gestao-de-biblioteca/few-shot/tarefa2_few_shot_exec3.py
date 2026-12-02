"""Sistema de gestão de biblioteca."""

from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum


class PerfilUsuario(Enum):
    """Perfis de usuários com regras distintas de empréstimo."""

    ESTUDANTE = "estudante"
    PROFESSOR = "professor"
    COMUNIDADE = "comunidade"


@dataclass(frozen=True)
class RegraPerfil:
    """Define limite de empréstimos simultâneos e prazo padrão em dias."""

    limite_emprestimos: int
    prazo_dias: int


@dataclass(frozen=True)
class FaixaMulta:
    """Define uma faixa progressiva de cobrança diária por atraso."""

    ate_dia: int | None
    valor_diario: float


REGRAS_PERFIL: dict[PerfilUsuario, RegraPerfil] = {
    PerfilUsuario.ESTUDANTE: RegraPerfil(limite_emprestimos=3, prazo_dias=14),
    PerfilUsuario.PROFESSOR: RegraPerfil(limite_emprestimos=5, prazo_dias=30),
    PerfilUsuario.COMUNIDADE: RegraPerfil(limite_emprestimos=2, prazo_dias=7),
}

FAIXAS_MULTA_ATRASO: tuple[FaixaMulta, ...] = (
    FaixaMulta(ate_dia=3, valor_diario=2.0),
    FaixaMulta(ate_dia=7, valor_diario=3.5),
    FaixaMulta(ate_dia=None, valor_diario=5.0),
)
TETO_MULTA_ATRASO = 100.0


class ErroBiblioteca(Exception):
    """Exceção base para erros de regra de negócio da biblioteca."""


class CadastroDuplicadoError(ErroBiblioteca):
    """Lançada ao tentar cadastrar livro ou usuário já existente."""


class RegistroNaoEncontradoError(ErroBiblioteca):
    """Lançada quando livro, usuário, empréstimo ou reserva não é encontrado."""


class ExemplarIndisponivelError(ErroBiblioteca):
    """Lançada quando não há exemplares disponíveis para empréstimo."""


class ReservaPrioritariaError(ExemplarIndisponivelError):
    """Lançada quando o exemplar disponível é prioritário ao primeiro da fila."""


class LimiteEmprestimosError(ErroBiblioteca):
    """Lançada quando o usuário atinge o limite de empréstimos ativos."""


class MultaPendenteError(ErroBiblioteca):
    """Lançada quando multas pendentes impedem novos empréstimos."""


class ReservaInvalidaError(ErroBiblioteca):
    """Lançada quando uma solicitação de reserva viola as regras da fila."""


class EmprestimoInvalidoError(ErroBiblioteca):
    """Lançada quando uma operação sobre empréstimo é inválida."""


def _normalizar_data(valor: date) -> date:
    """Converte datetime para date quando necessário."""
    if isinstance(valor, datetime):
        return valor.date()
    return valor


def _resolver_data(valor: date | None) -> date:
    """Retorna a data normalizada ou a data atual quando omitida."""
    if valor is None:
        return date.today()
    return _normalizar_data(valor)


@dataclass(frozen=True)
class DadosLivro:
    """Parâmetros de entrada para cadastro de um novo livro."""

    isbn: str
    titulo: str
    autor: str
    ano_publicacao: int
    quantidade_exemplares: int


@dataclass(frozen=True)
class DadosUsuario:
    """Parâmetros de entrada para cadastro de um novo usuário."""

    identificador: str
    nome: str
    perfil: PerfilUsuario


@dataclass
class Livro:
    """Representa uma obra catalogada e seu controle de exemplares."""

    isbn: str
    titulo: str
    autor: str
    ano_publicacao: int
    quantidade_exemplares: int
    exemplares_disponiveis: int


@dataclass
class Usuario:
    """Representa um leitor cadastrado na biblioteca."""

    identificador: str
    nome: str
    perfil: PerfilUsuario
    multas_pendentes: float = 0.0

    @property
    def limite_emprestimos(self) -> int:
        """Retorna o limite de empréstimos simultâneos do perfil."""
        return REGRAS_PERFIL[self.perfil].limite_emprestimos

    @property
    def prazo_emprestimo_dias(self) -> int:
        """Retorna o prazo padrão em dias definido para o perfil."""
        return REGRAS_PERFIL[self.perfil].prazo_dias


@dataclass
class Emprestimo:
    """Representa o empréstimo de um exemplar a um usuário."""

    identificador: str
    isbn: str
    usuario_id: str
    data_emprestimo: date
    data_prevista_devolucao: date
    data_devolucao: date | None = None
    multa_gerada: float = 0.0

    @property
    def ativo(self) -> bool:
        """Indica se o empréstimo ainda não foi devolvido."""
        return self.data_devolucao is None

    def dias_atraso(self, referencia: date | None = None) -> int:
        """Calcula os dias de atraso na devolução ou até a data de referência."""
        data_base = self.data_devolucao
        if data_base is None:
            data_base = _resolver_data(referencia)
        return max(0, (data_base - self.data_prevista_devolucao).days)


@dataclass
class Reserva:
    """Representa uma reserva ativa em fila FIFO para um livro."""

    identificador: str
    isbn: str
    usuario_id: str
    criada_em: date


class Biblioteca:
    """Gerencia acervo, usuários, empréstimos, reservas e multas."""

    def __init__(self) -> None:
        self._livros: dict[str, Livro] = {}
        self._usuarios: dict[str, Usuario] = {}
        self._emprestimos: dict[str, Emprestimo] = {}
        self._reservas: dict[str, deque[Reserva]] = {}
        self._sequencia_emprestimo = 0
        self._sequencia_reserva = 0

    def cadastrar_livro(self, dados: DadosLivro) -> Livro:
        """Cadastra um livro no acervo impedindo duplicidade de ISBN."""
        isbn_limpo = self._normalizar_texto_obrigatorio(dados.isbn, "ISBN")
        isbn_norm = self._normalizar_isbn(isbn_limpo)
        titulo = self._normalizar_texto_obrigatorio(dados.titulo, "Título")
        autor = self._normalizar_texto_obrigatorio(dados.autor, "Autor")

        if dados.ano_publicacao <= 0:
            raise ValueError("O ano de publicação deve ser positivo.")
        if dados.quantidade_exemplares <= 0:
            raise ValueError("A quantidade de exemplares deve ser positiva.")
        if isbn_norm in self._livros:
            raise CadastroDuplicadoError(f"Livro com ISBN {isbn_limpo} já cadastrado.")

        livro = Livro(
            isbn=isbn_limpo,
            titulo=titulo,
            autor=autor,
            ano_publicacao=dados.ano_publicacao,
            quantidade_exemplares=dados.quantidade_exemplares,
            exemplares_disponiveis=dados.quantidade_exemplares,
        )
        self._livros[isbn_norm] = livro
        self._reservas[isbn_norm] = deque()
        return livro

    def consultar_por_isbn(self, isbn: str) -> Livro | None:
        """Busca um livro pelo ISBN exato, retornando None se não existir."""
        chave = self._extrair_chave_isbn(isbn)
        if not chave:
            return None
        return self._livros.get(chave)

    def consultar_por_titulo(self, titulo: str) -> list[Livro]:
        """Consulta livros por correspondência parcial de título."""
        termo = titulo.strip().casefold()
        if not termo:
            return []
        return [
            livro
            for livro in self._livros.values()
            if termo in livro.titulo.casefold()
        ]

    def consultar_por_autor(self, autor: str) -> list[Livro]:
        """Consulta livros por correspondência parcial de autor."""
        termo = autor.strip().casefold()
        if not termo:
            return []
        return [
            livro
            for livro in self._livros.values()
            if termo in livro.autor.casefold()
        ]

    def cadastrar_usuario(self, dados: DadosUsuario) -> Usuario:
        """Cadastra um usuário validando identificador único e perfil."""
        identificador = self._normalizar_texto_obrigatorio(
            dados.identificador, "Identificador do usuário"
        )
        nome = self._normalizar_texto_obrigatorio(dados.nome, "Nome do usuário")
        if not isinstance(dados.perfil, PerfilUsuario):
            raise ValueError("Perfil de usuário inválido.")
        if identificador in self._usuarios:
            raise CadastroDuplicadoError(
                f"Usuário {identificador} já está cadastrado."
            )

        usuario = Usuario(
            identificador=identificador,
            nome=nome,
            perfil=dados.perfil,
        )
        self._usuarios[identificador] = usuario
        return usuario

    def consultar_usuario(self, identificador: str) -> Usuario | None:
        """Retorna um usuário pelo identificador ou None se não existir."""
        chave = identificador.strip()
        if not chave:
            return None
        return self._usuarios.get(chave)

    def registrar_emprestimo(
        self,
        isbn: str,
        usuario_id: str,
        data_emprestimo: date | None = None,
    ) -> Emprestimo:
        """Registra um empréstimo validando regras de perfil, estoque e reserva."""
        isbn_norm = self._normalizar_isbn(isbn)
        usuario_chave = self._normalizar_texto_obrigatorio(
            usuario_id, "Identificador do usuário"
        )
        livro = self._obter_livro(isbn_norm)
        usuario = self._obter_usuario(usuario_chave)
        data_inicio = _resolver_data(data_emprestimo)

        self._validar_emprestimo(livro, isbn_norm, usuario)
        self._consumir_reserva_prioritaria(isbn_norm, usuario.identificador)

        livro.exemplares_disponiveis -= 1
        self._sequencia_emprestimo += 1
        prazo = usuario.prazo_emprestimo_dias

        emprestimo = Emprestimo(
            identificador=f"EMP-{self._sequencia_emprestimo:04d}",
            isbn=livro.isbn,
            usuario_id=usuario.identificador,
            data_emprestimo=data_inicio,
            data_prevista_devolucao=data_inicio + timedelta(days=prazo),
        )
        self._emprestimos[emprestimo.identificador] = emprestimo
        return emprestimo

    def registrar_devolucao(
        self,
        emprestimo_id: str,
        data_devolucao: date | None = None,
    ) -> Emprestimo:
        """Encerra um empréstimo, atualiza o estoque e acumula eventual multa."""
        emprestimo = self._obter_emprestimo(emprestimo_id)
        if not emprestimo.ativo:
            raise EmprestimoInvalidoError(
                f"Empréstimo {emprestimo.identificador} já foi devolvido."
            )

        data_efetiva = _resolver_data(data_devolucao)
        if data_efetiva < emprestimo.data_emprestimo:
            raise ValueError(
                "A data de devolução não pode ser anterior ao empréstimo."
            )

        isbn_norm = self._normalizar_isbn(emprestimo.isbn)
        livro = self._obter_livro(isbn_norm)
        usuario = self._obter_usuario(emprestimo.usuario_id)

        dias_atraso = max(0, (data_efetiva - emprestimo.data_prevista_devolucao).days)
        multa = self._calcular_multa(dias_atraso)

        emprestimo.data_devolucao = data_efetiva
        emprestimo.multa_gerada = multa
        livro.exemplares_disponiveis += 1

        if multa > 0.0:
            usuario.multas_pendentes = round(usuario.multas_pendentes + multa, 2)

        return emprestimo

    def reservar_livro(
        self,
        isbn: str,
        usuario_id: str,
        data_reserva: date | None = None,
    ) -> Reserva:
        """Insere o usuário na fila FIFO de reservas quando não há cópia livre."""
        isbn_norm = self._normalizar_isbn(isbn)
        usuario_chave = self._normalizar_texto_obrigatorio(
            usuario_id, "Identificador do usuário"
        )
        livro = self._obter_livro(isbn_norm)
        usuario = self._obter_usuario(usuario_chave)
        fila = self._reservas[isbn_norm]

        if livro.exemplares_disponiveis > 0 and not fila:
            raise ReservaInvalidaError(
                "Há exemplares disponíveis para empréstimo imediato."
            )
        if self._usuario_possui_emprestimo_ativo(isbn_norm, usuario.identificador):
            raise ReservaInvalidaError(
                "Usuário já possui empréstimo ativo deste livro."
            )
        if any(reserva.usuario_id == usuario.identificador for reserva in fila):
            raise ReservaInvalidaError(
                "Usuário já possui reserva ativa para este livro."
            )

        data_efetiva = _resolver_data(data_reserva)
        self._sequencia_reserva += 1
        reserva = Reserva(
            identificador=f"RES-{self._sequencia_reserva:04d}",
            isbn=livro.isbn,
            usuario_id=usuario.identificador,
            criada_em=data_efetiva,
        )
        fila.append(reserva)
        return reserva

    def cancelar_reserva(self, isbn: str, usuario_id: str) -> Reserva:
        """Remove a reserva ativa do usuário na fila de um livro."""
        isbn_norm = self._normalizar_isbn(isbn)
        usuario_chave = self._normalizar_texto_obrigatorio(
            usuario_id, "Identificador do usuário"
        )
        self._obter_livro(isbn_norm)
        usuario = self._obter_usuario(usuario_chave)

        fila = self._reservas[isbn_norm]
        for reserva in fila:
            if reserva.usuario_id == usuario.identificador:
                fila.remove(reserva)
                return reserva

        raise RegistroNaoEncontradoError(
            "Reserva ativa não encontrada para o usuário e livro informados."
        )

    def listar_reservas(self, isbn: str) -> list[Reserva]:
        """Retorna a fila atual de reservas de um livro em ordem FIFO."""
        isbn_norm = self._normalizar_isbn(isbn)
        self._obter_livro(isbn_norm)
        return list(self._reservas[isbn_norm])

    def listar_emprestimos_ativos(
        self, usuario_id: str | None = None
    ) -> list[Emprestimo]:
        """Lista empréstimos ativos de todos os usuários ou de um específico."""
        if usuario_id is None:
            return [emp for emp in self._emprestimos.values() if emp.ativo]

        usuario_chave = self._normalizar_texto_obrigatorio(
            usuario_id, "Identificador do usuário"
        )
        usuario = self._obter_usuario(usuario_chave)
        return [
            emp
            for emp in self._emprestimos.values()
            if emp.ativo and emp.usuario_id == usuario.identificador
        ]

    def consultar_multas(self, usuario_id: str) -> float:
        """Consulta o saldo total de multas pendentes do usuário."""
        usuario_chave = self._normalizar_texto_obrigatorio(
            usuario_id, "Identificador do usuário"
        )
        return self._obter_usuario(usuario_chave).multas_pendentes

    def quitar_multas(self, usuario_id: str, valor: float | None = None) -> float:
        """Registra quitação total ou parcial de multas e retorna o saldo restante."""
        usuario_chave = self._normalizar_texto_obrigatorio(
            usuario_id, "Identificador do usuário"
        )
        usuario = self._obter_usuario(usuario_chave)

        if valor is None:
            usuario.multas_pendentes = 0.0
            return 0.0

        if valor <= 0.0:
            raise ValueError("O valor do pagamento deve ser positivo.")
        if valor > usuario.multas_pendentes:
            raise ValueError("O valor informado excede as multas pendentes.")

        restante = round(usuario.multas_pendentes - valor, 2)
        usuario.multas_pendentes = 0.0 if restante <= 0.0 else restante
        return usuario.multas_pendentes

    def _extrair_chave_isbn(self, isbn: str) -> str:
        """Remove hífens e espaços para indexação consistente de ISBN."""
        return isbn.strip().replace("-", "").replace(" ", "").upper()

    def _normalizar_isbn(self, isbn: str) -> str:
        """Normaliza e valida o ISBN informado."""
        chave = self._extrair_chave_isbn(isbn)
        if not chave:
            raise ValueError("ISBN não pode ser vazio.")
        return chave

    def _normalizar_texto_obrigatorio(self, valor: str, campo: str) -> str:
        """Remove espaços externos e valida obrigatoriedade de texto."""
        limpo = valor.strip()
        if not limpo:
            raise ValueError(f"{campo} é obrigatório.")
        return limpo

    def _obter_livro(self, isbn_norm: str) -> Livro:
        """Recupera um livro cadastrado ou lança exceção."""
        livro = self._livros.get(isbn_norm)
        if livro is None:
            raise RegistroNaoEncontradoError("Livro não encontrado no acervo.")
        return livro

    def _obter_usuario(self, usuario_id: str) -> Usuario:
        """Recupera um usuário cadastrado ou lança exceção."""
        usuario = self._usuarios.get(usuario_id)
        if usuario is None:
            raise RegistroNaoEncontradoError(
                f"Usuário {usuario_id} não encontrado."
            )
        return usuario

    def _obter_emprestimo(self, emprestimo_id: str) -> Emprestimo:
        """Recupera um empréstimo cadastrado ou lança exceção."""
        chave = self._normalizar_texto_obrigatorio(
            emprestimo_id, "Identificador do empréstimo"
        )
        emprestimo = self._emprestimos.get(chave)
        if emprestimo is None:
            raise RegistroNaoEncontradoError(
                f"Empréstimo {chave} não encontrado."
            )
        return emprestimo

    def _contar_emprestimos_ativos(self, usuario_id: str) -> int:
        """Conta quantos empréstimos ativos o usuário possui."""
        return sum(
            1
            for emp in self._emprestimos.values()
            if emp.ativo and emp.usuario_id == usuario_id
        )

    def _usuario_possui_emprestimo_ativo(
        self, isbn_norm: str, usuario_id: str
    ) -> bool:
        """Verifica se o usuário está com empréstimo ativo para o ISBN."""
        return any(
            emp.ativo
            and emp.usuario_id == usuario_id
            and self._extrair_chave_isbn(emp.isbn) == isbn_norm
            for emp in self._emprestimos.values()
        )

    def _validar_emprestimo(
        self, livro: Livro, isbn_norm: str, usuario: Usuario
    ) -> None:
        """Valida multas, limite do perfil, estoque e prioridade de reserva."""
        if usuario.multas_pendentes > 0.0:
            raise MultaPendenteError(
                f"Usuário {usuario.identificador} possui multas pendentes."
            )
        ativos = self._contar_emprestimos_ativos(usuario.identificador)
        if ativos >= usuario.limite_emprestimos:
            raise LimiteEmprestimosError(
                f"Usuário {usuario.identificador} atingiu o limite de empréstimos."
            )
        if livro.exemplares_disponiveis <= 0:
            raise ExemplarIndisponivelError(
                f"Não há exemplares disponíveis para o ISBN {livro.isbn}."
            )

        fila = self._reservas[isbn_norm]
        if fila and fila[0].usuario_id != usuario.identificador:
            raise ReservaPrioritariaError(
                "Exemplar reservado prioritariamente para o primeiro usuário da fila."
            )

    def _consumir_reserva_prioritaria(
        self, isbn_norm: str, usuario_id: str
    ) -> None:
        """Remove o primeiro usuário da fila ao efetivar o empréstimo reservado."""
        fila = self._reservas[isbn_norm]
        if fila and fila[0].usuario_id == usuario_id:
            fila.popleft()

    def _calcular_multa(self, dias_atraso: int) -> float:
        """Calcula a multa progressiva por faixas diárias com teto máximo."""
        if dias_atraso <= 0:
            return 0.0

        total = 0.0
        limite_anterior = 0
        for faixa in FAIXAS_MULTA_ATRASO:
            if faixa.ate_dia is None:
                dias_na_faixa = dias_atraso - limite_anterior
            else:
                dias_na_faixa = min(dias_atraso, faixa.ate_dia) - limite_anterior

            if dias_na_faixa > 0:
                total += dias_na_faixa * faixa.valor_diario
            if faixa.ate_dia is None or dias_atraso <= faixa.ate_dia:
                break
            limite_anterior = faixa.ate_dia

        return round(min(total, TETO_MULTA_ATRASO), 2)
