"""Sistema de gestão de biblioteca."""

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum


class PerfilUsuario(Enum):
    """Perfis de usuário com regras próprias de empréstimo."""

    ESTUDANTE = "estudante"
    PROFESSOR = "professor"
    COMUNIDADE = "comunidade"


@dataclass(frozen=True)
class ConfiguracaoPerfil:
    """Define o limite de empréstimos simultâneos e o prazo padrão em dias."""

    limite_emprestimos: int
    prazo_dias: int


REGRAS_PERFIL: dict[PerfilUsuario, ConfiguracaoPerfil] = {
    PerfilUsuario.ESTUDANTE: ConfiguracaoPerfil(limite_emprestimos=3, prazo_dias=14),
    PerfilUsuario.PROFESSOR: ConfiguracaoPerfil(limite_emprestimos=5, prazo_dias=30),
    PerfilUsuario.COMUNIDADE: ConfiguracaoPerfil(limite_emprestimos=2, prazo_dias=7),
}

# Cada tupla representa (limite_superior_dias_ou_None, valor_diario_na_faixa)
FAIXAS_MULTA_PROGRESSIVA: tuple[tuple[int | None, float], ...] = (
    (5, 2.00),
    (15, 4.00),
    (None, 6.00),
)
TETO_MULTA_EMPRESTIMO: float | None = 150.00


class ErroBiblioteca(Exception):
    """Exceção base para erros de regra de negócio da biblioteca."""


class CadastroDuplicadoError(ErroBiblioteca):
    """Lançada ao tentar cadastrar ISBN ou usuário já existente."""


class RegistroNaoEncontradoError(ErroBiblioteca):
    """Lançada quando livro, usuário, empréstimo ou reserva não é encontrado."""


class ExemplarIndisponivelError(ErroBiblioteca):
    """Lançada quando não há exemplar livre ou disponível para o usuário."""


class LimiteEmprestimosError(ErroBiblioteca):
    """Lançada quando o usuário atinge o limite de empréstimos do perfil."""


class MultaPendenteError(ErroBiblioteca):
    """Lançada quando o usuário possui multas pendentes que bloqueiam empréstimos."""


class ReservaInvalidaError(ErroBiblioteca):
    """Lançada quando uma operação de reserva viola as regras da biblioteca."""


class EmprestimoInvalidoError(ErroBiblioteca):
    """Lançada quando o empréstimo não é válido ou já foi encerrado."""


@dataclass(frozen=True)
class DadosLivro:
    """Parâmetros de entrada para cadastro de um livro."""

    isbn: str
    titulo: str
    autor: str
    ano_publicacao: int
    quantidade_exemplares: int


@dataclass(frozen=True)
class DadosUsuario:
    """Parâmetros de entrada para cadastro de um usuário."""

    identificador: str
    nome: str
    perfil: PerfilUsuario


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
    def possui_disponivel(self) -> bool:
        """Indica se há ao menos um exemplar físico disponível no acervo."""
        return self.exemplares_disponiveis > 0


@dataclass
class Usuario:
    """Representa um leitor cadastrado na biblioteca."""

    identificador: str
    nome: str
    perfil: PerfilUsuario
    multa_pendente: float = 0.0

    @property
    def limite_emprestimos(self) -> int:
        """Retorna a quantidade máxima de empréstimos simultâneos permitidos."""
        return REGRAS_PERFIL[self.perfil].limite_emprestimos

    @property
    def prazo_emprestimo_dias(self) -> int:
        """Retorna o prazo padrão de empréstimo em dias para o perfil."""
        return REGRAS_PERFIL[self.perfil].prazo_dias

    @property
    def possui_multa_pendente(self) -> bool:
        """Indica se o usuário possui saldo devedor de multas."""
        return self.multa_pendente > 0.0


@dataclass
class Emprestimo:
    """Representa o registro de empréstimo de um exemplar a um usuário."""

    identificador: str
    isbn: str
    usuario_id: str
    data_emprestimo: date
    data_prevista_devolucao: date
    data_devolucao: date | None = None
    multa_aplicada: float = 0.0

    @property
    def ativo(self) -> bool:
        """Indica se o exemplar ainda não foi devolvido."""
        return self.data_devolucao is None

    def dias_atraso(self, referencia: date | None = None) -> int:
        """Calcula os dias de atraso na devolução ou em uma data de referência."""
        data_base = self.data_devolucao if self.data_devolucao is not None else referencia
        if data_base is None:
            raise EmprestimoInvalidoError(
                "Informe uma data de referência para empréstimo ativo."
            )
        if isinstance(data_base, datetime):
            data_base = data_base.date()
        return max(0, (data_base - self.data_prevista_devolucao).days)

    def esta_atrasado(self, referencia: date) -> bool:
        """Verifica se o empréstimo ativo ultrapassou a data prevista."""
        data_ref = referencia.date() if isinstance(referencia, datetime) else referencia
        return self.ativo and data_ref > self.data_prevista_devolucao


@dataclass
class Reserva:
    """Representa uma posição na fila de reserva de um livro."""

    identificador: str
    isbn: str
    usuario_id: str
    solicitada_em: date
    ativa: bool = True
    concluida_em: date | None = None
    cancelada_em: date | None = None


class Biblioteca:
    """Gerencia acervo, usuários, empréstimos, reservas e multas."""

    def __init__(self, teto_multa: float | None = TETO_MULTA_EMPRESTIMO) -> None:
        if teto_multa is not None and teto_multa < 0:
            raise ValueError("O teto máximo da multa não pode ser negativo.")
        self._teto_multa = teto_multa
        self._livros: dict[str, Livro] = {}
        self._usuarios: dict[str, Usuario] = {}
        self._emprestimos: dict[str, Emprestimo] = {}
        self._reservas_por_livro: dict[str, deque[Reserva]] = {}
        self._sequencia_emprestimo = 0
        self._sequencia_reserva = 0

    def cadastrar_livro(self, dados: DadosLivro) -> Livro:
        """Cadastra um novo livro validando unicidade de ISBN e campos."""
        chave_isbn = self._normalizar_chave_isbn(dados.isbn)
        if chave_isbn in self._livros:
            raise CadastroDuplicadoError(f"Livro com ISBN {dados.isbn.strip()} já cadastrado.")

        titulo_limpo = dados.titulo.strip()
        autor_limpo = dados.autor.strip()
        if not titulo_limpo or not autor_limpo:
            raise ValueError("Título e autor são obrigatórios.")
        if dados.ano_publicacao <= 0:
            raise ValueError("O ano de publicação deve ser positivo.")
        if dados.quantidade_exemplares <= 0:
            raise ValueError("A quantidade de exemplares deve ser positiva.")

        livro = Livro(
            isbn=dados.isbn.strip(),
            titulo=titulo_limpo,
            autor=autor_limpo,
            ano_publicacao=dados.ano_publicacao,
            total_exemplares=dados.quantidade_exemplares,
            exemplares_disponiveis=dados.quantidade_exemplares,
        )
        self._livros[chave_isbn] = livro
        self._reservas_por_livro[chave_isbn] = deque()
        return livro

    def consultar_livro_por_isbn(self, isbn: str) -> Livro | None:
        """Busca um livro pelo ISBN exato (ignorando espaços e hifens)."""
        chave_isbn = self._chave_isbn(isbn)
        if not chave_isbn:
            return None
        return self._livros.get(chave_isbn)

    def consultar_livros_por_titulo(self, termo: str) -> list[Livro]:
        """Consulta livros cujo título contenha o termo informado."""
        return self._filtrar_livros(termo, lambda livro: livro.titulo)

    def consultar_livros_por_autor(self, termo: str) -> list[Livro]:
        """Consulta livros cujo autor contenha o termo informado."""
        return self._filtrar_livros(termo, lambda livro: livro.autor)

    def cadastrar_usuario(self, dados: DadosUsuario) -> Usuario:
        """Cadastra um usuário validando identificador único e perfil."""
        identificador_limpo = self._normalizar_identificador(dados.identificador)
        if identificador_limpo in self._usuarios:
            raise CadastroDuplicadoError(
                f"Usuário {identificador_limpo} já cadastrado."
            )

        nome_limpo = dados.nome.strip()
        if not nome_limpo:
            raise ValueError("O nome do usuário é obrigatório.")
        if not isinstance(dados.perfil, PerfilUsuario):
            raise ValueError("Perfil de usuário inválido.")

        usuario = Usuario(
            identificador=identificador_limpo,
            nome=nome_limpo,
            perfil=dados.perfil,
        )
        self._usuarios[identificador_limpo] = usuario
        return usuario

    def consultar_usuario(self, identificador: str) -> Usuario | None:
        """Busca um usuário pelo identificador."""
        identificador_limpo = identificador.strip()
        if not identificador_limpo:
            return None
        return self._usuarios.get(identificador_limpo)

    def emprestar_livro(
        self,
        isbn: str,
        usuario_id: str,
        data_emprestimo: date | None = None,
    ) -> Emprestimo:
        """Registra um empréstimo validando regras do usuário, estoque e reservas."""
        chave_isbn = self._normalizar_chave_isbn(isbn)
        uid_norm = self._normalizar_identificador(usuario_id)
        data_ref = self._normalizar_data(data_emprestimo)

        livro = self._obter_livro(chave_isbn)
        usuario = self._obter_usuario(uid_norm)

        self._validar_elegibilidade_emprestimo(usuario)
        fila = self._reservas_por_livro[chave_isbn]
        self._validar_disponibilidade_para_usuario(livro, fila, uid_norm)

        if fila and fila[0].usuario_id == uid_norm:
            reserva = fila.popleft()
            reserva.ativa = False
            reserva.concluida_em = data_ref

        livro.exemplares_disponiveis -= 1
        self._sequencia_emprestimo += 1
        emprestimo = Emprestimo(
            identificador=f"EMP-{self._sequencia_emprestimo:04d}",
            isbn=livro.isbn,
            usuario_id=uid_norm,
            data_emprestimo=data_ref,
            data_prevista_devolucao=data_ref + timedelta(days=usuario.prazo_emprestimo_dias),
        )
        self._emprestimos[emprestimo.identificador] = emprestimo
        return emprestimo

    def devolver_livro(
        self,
        emprestimo_id: str,
        data_devolucao: date | None = None,
    ) -> Emprestimo:
        """Encerra um empréstimo, atualiza estoque e acumula multa por atraso."""
        id_limpo = self._normalizar_identificador(emprestimo_id)
        emprestimo = self._obter_emprestimo(id_limpo)
        if not emprestimo.ativo:
            raise EmprestimoInvalidoError(f"Empréstimo {id_limpo} já foi devolvido.")

        data_dev = self._normalizar_data(data_devolucao)
        if data_dev < emprestimo.data_emprestimo:
            raise ValueError("A data de devolução não pode ser anterior ao empréstimo.")

        dias_atraso = emprestimo.dias_atraso(data_dev)
        multa = self.calcular_multa_por_atraso(dias_atraso)

        emprestimo.data_devolucao = data_dev
        emprestimo.multa_aplicada = multa

        usuario = self._usuarios[emprestimo.usuario_id]
        usuario.multa_pendente = round(usuario.multa_pendente + multa, 2)

        livro = self._livros[self._chave_isbn(emprestimo.isbn)]
        livro.exemplares_disponiveis += 1
        return emprestimo

    def reservar_livro(
        self,
        isbn: str,
        usuario_id: str,
        data_reserva: date | None = None,
    ) -> Reserva:
        """Insere o usuário na fila FIFO de reserva quando não há exemplar livre."""
        chave_isbn = self._normalizar_chave_isbn(isbn)
        uid_norm = self._normalizar_identificador(usuario_id)
        data_ref = self._normalizar_data(data_reserva)

        livro = self._obter_livro(chave_isbn)
        self._obter_usuario(uid_norm)

        if self._usuario_possui_emprestimo_ativo(uid_norm, chave_isbn):
            raise ReservaInvalidaError(
                "Usuário não pode reservar um livro que já está emprestado a ele."
            )

        fila = self._reservas_por_livro[chave_isbn]
        if any(reserva.usuario_id == uid_norm for reserva in fila):
            raise ReservaInvalidaError(
                "Usuário já possui reserva ativa para este livro."
            )

        exemplares_livres = livro.exemplares_disponiveis - len(fila)
        if exemplares_livres > 0:
            raise ReservaInvalidaError(
                "Há exemplares disponíveis para empréstimo imediato."
            )

        self._sequencia_reserva += 1
        reserva = Reserva(
            identificador=f"RES-{self._sequencia_reserva:04d}",
            isbn=livro.isbn,
            usuario_id=uid_norm,
            solicitada_em=data_ref,
        )
        fila.append(reserva)
        return reserva

    def cancelar_reserva(
        self,
        isbn: str,
        usuario_id: str,
        data_cancelamento: date | None = None,
    ) -> Reserva:
        """Cancela a reserva ativa do usuário mantendo a ordem FIFO restante."""
        chave_isbn = self._normalizar_chave_isbn(isbn)
        uid_norm = self._normalizar_identificador(usuario_id)
        data_ref = self._normalizar_data(data_cancelamento)

        livro = self._obter_livro(chave_isbn)
        self._obter_usuario(uid_norm)

        fila = self._reservas_por_livro[chave_isbn]
        for reserva in fila:
            if reserva.usuario_id == uid_norm:
                fila.remove(reserva)
                reserva.ativa = False
                reserva.cancelada_em = data_ref
                return reserva

        raise ReservaInvalidaError(
            f"Reserva ativa não encontrada para usuário {uid_norm} e ISBN {livro.isbn}."
        )

    def listar_reservas(self, isbn: str) -> list[Reserva]:
        """Retorna a fila de reservas ativas do livro em ordem de chegada."""
        chave_isbn = self._normalizar_chave_isbn(isbn)
        self._obter_livro(chave_isbn)
        return list(self._reservas_por_livro[chave_isbn])

    def listar_emprestimos_ativos(self, usuario_id: str | None = None) -> list[Emprestimo]:
        """Lista empréstimos em aberto, opcionalmente filtrados por usuário."""
        if usuario_id is None:
            return [emp for emp in self._emprestimos.values() if emp.ativo]

        uid_norm = self._normalizar_identificador(usuario_id)
        self._obter_usuario(uid_norm)
        return [
            emp
            for emp in self._emprestimos.values()
            if emp.ativo and emp.usuario_id == uid_norm
        ]

    def consultar_multa(self, usuario_id: str) -> float:
        """Consulta o valor total de multas pendentes do usuário."""
        uid_norm = self._normalizar_identificador(usuario_id)
        return self._obter_usuario(uid_norm).multa_pendente

    def quitar_multas(self, usuario_id: str, valor: float | None = None) -> float:
        """Quita total ou parcialmente a multa pendente e retorna o saldo restante."""
        uid_norm = self._normalizar_identificador(usuario_id)
        usuario = self._obter_usuario(uid_norm)

        if valor is None:
            usuario.multa_pendente = 0.0
            return 0.0

        if valor <= 0:
            raise ValueError("O valor de pagamento deve ser positivo.")
        if round(valor, 2) > round(usuario.multa_pendente, 2):
            raise ValueError("O valor informado excede a multa pendente.")

        usuario.multa_pendente = max(0.0, round(usuario.multa_pendente - valor, 2))
        return usuario.multa_pendente

    def calcular_multa_por_atraso(self, dias_atraso: int) -> float:
        """Calcula a multa progressiva conforme as faixas de dias de atraso."""
        if dias_atraso < 0:
            raise ValueError("Os dias de atraso não podem ser negativos.")
        if dias_atraso == 0:
            return 0.0

        total = 0.0
        dias_anteriores = 0
        for limite_superior, valor_diario in FAIXAS_MULTA_PROGRESSIVA:
            if dias_atraso <= dias_anteriores:
                break
            if limite_superior is None:
                dias_na_faixa = dias_atraso - dias_anteriores
            else:
                dias_na_faixa = min(dias_atraso, limite_superior) - dias_anteriores
                dias_anteriores = limite_superior
            if dias_na_faixa > 0:
                total += dias_na_faixa * valor_diario

        if self._teto_multa is not None:
            total = min(total, self._teto_multa)
        return round(total, 2)

    def _chave_isbn(self, isbn: str) -> str:
        """Gera a chave canônica do ISBN removendo espaços e hifens."""
        return isbn.strip().replace("-", "").replace(" ", "").upper()

    def _normalizar_chave_isbn(self, isbn: str) -> str:
        """Valida e retorna a chave canônica do ISBN."""
        chave = self._chave_isbn(isbn)
        if not chave:
            raise ValueError("ISBN inválido.")
        return chave

    def _normalizar_identificador(self, identificador: str) -> str:
        """Padroniza e valida identificadores textuais não vazios."""
        identificador_limpo = identificador.strip()
        if not identificador_limpo:
            raise ValueError("Identificador não pode ser vazio.")
        return identificador_limpo

    def _normalizar_data(self, referencia: date | None) -> date:
        """Converte referência opcional de data/datetime em date."""
        if referencia is None:
            return date.today()
        if isinstance(referencia, datetime):
            return referencia.date()
        return referencia

    def _obter_livro(self, chave_isbn: str) -> Livro:
        """Recupera um livro pela chave do ISBN ou lança exceção."""
        livro = self._livros.get(chave_isbn)
        if livro is None:
            raise RegistroNaoEncontradoError(f"Livro {chave_isbn} não encontrado.")
        return livro

    def _obter_usuario(self, usuario_id: str) -> Usuario:
        """Recupera um usuário pelo identificador ou lança exceção."""
        usuario = self._usuarios.get(usuario_id)
        if usuario is None:
            raise RegistroNaoEncontradoError(f"Usuário {usuario_id} não encontrado.")
        return usuario

    def _obter_emprestimo(self, emprestimo_id: str) -> Emprestimo:
        """Recupera um empréstimo pelo identificador ou lança exceção."""
        emprestimo = self._emprestimos.get(emprestimo_id)
        if emprestimo is None:
            raise RegistroNaoEncontradoError(
                f"Empréstimo {emprestimo_id} não encontrado."
            )
        return emprestimo

    def _filtrar_livros(
        self, termo: str, extrator: Callable[[Livro], str]
    ) -> list[Livro]:
        """Filtra livros por correspondência parcial sem distinção de maiúsculas."""
        termo_norm = termo.strip().casefold()
        if not termo_norm:
            return []
        return [
            livro
            for livro in self._livros.values()
            if termo_norm in extrator(livro).casefold()
        ]

    def _contar_emprestimos_ativos(self, usuario_id: str) -> int:
        """Conta quantos empréstimos ativos o usuário possui atualmente."""
        return sum(
            1
            for emp in self._emprestimos.values()
            if emp.ativo and emp.usuario_id == usuario_id
        )

    def _usuario_possui_emprestimo_ativo(
        self, usuario_id: str, chave_isbn: str
    ) -> bool:
        """Verifica se o usuário já possui empréstimo ativo do livro."""
        return any(
            emp.ativo
            and emp.usuario_id == usuario_id
            and self._chave_isbn(emp.isbn) == chave_isbn
            for emp in self._emprestimos.values()
        )

    def _validar_elegibilidade_emprestimo(self, usuario: Usuario) -> None:
        """Valida ausência de multas pendentes e respeito ao limite do perfil."""
        if usuario.possui_multa_pendente:
            raise MultaPendenteError(
                f"Usuário {usuario.identificador} possui multa pendente de R$ {usuario.multa_pendente:.2f}."
            )
        if self._contar_emprestimos_ativos(usuario.identificador) >= usuario.limite_emprestimos:
            raise LimiteEmprestimosError(
                f"Usuário {usuario.identificador} atingiu o limite de {usuario.limite_emprestimos} empréstimos."
            )

    def _validar_disponibilidade_para_usuario(
        self,
        livro: Livro,
        fila: deque[Reserva],
        usuario_id: str,
    ) -> None:
        """Garante exemplar disponível respeitando a prioridade da fila de reservas."""
        if not livro.possui_disponivel:
            raise ExemplarIndisponivelError(
                f"Não há exemplares disponíveis para o livro {livro.isbn}."
            )

        exemplares_livres = livro.exemplares_disponiveis - len(fila)
        if fila and fila[0].usuario_id != usuario_id and exemplares_livres <= 0:
            raise ExemplarIndisponivelError(
                f"O exemplar do livro {livro.isbn} está reservado com prioridade para o primeiro usuário da fila."
            )
