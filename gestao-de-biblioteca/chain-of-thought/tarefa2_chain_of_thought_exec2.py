from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from typing import Deque, Dict, List, Optional, Sequence, Union
import uuid


# =============================================================================
# Exceções de Domínio
# =============================================================================


class BibliotecaError(Exception):
    """Exceção base para todos os erros do sistema de biblioteca."""


class ValidacaoError(BibliotecaError):
    """Lançada quando argumentos fornecidos possuem tipo ou valor inválido."""


class EntidadeJaExisteError(BibliotecaError):
    """Lançada ao tentar cadastrar uma entidade com identificador duplicado."""


class EntidadeNaoEncontradaError(BibliotecaError):
    """Exceção base para entidades não localizadas no repositório."""


class LivroNaoEncontradoError(EntidadeNaoEncontradaError):
    """Lançada quando um livro não é encontrado pelo ISBN informado."""


class UsuarioNaoEncontradoError(EntidadeNaoEncontradaError):
    """Lançada quando um usuário não é encontrado pelo identificador informado."""


class EmprestimoNaoEncontradoError(EntidadeNaoEncontradaError):
    """Lançada quando um empréstimo não é encontrado pelo ID informado."""


class ReservaNaoEncontradaError(EntidadeNaoEncontradaError):
    """Lançada quando não há reserva ativa correspondente."""


class RegraNegocioError(BibliotecaError):
    """Exceção base para violações de políticas e regras de negócio."""


class ExemplarIndisponivelError(RegraNegocioError):
    """Lançada quando não há exemplares disponíveis para empréstimo."""


class LimiteEmprestimosAtingidoError(RegraNegocioError):
    """Lançada quando o usuário atinge o limite simultâneo do seu perfil."""


class UsuarioComMultaPendenteError(RegraNegocioError):
    """Lançada quando o usuário possui multas pendentes que bloqueiam empréstimos."""


class EmprestimoJaDevolvidoError(RegraNegocioError):
    """Lançada ao tentar devolver um empréstimo que já foi encerrado."""


class ReservaNaoPermitidaError(RegraNegocioError):
    """Lançada quando uma solicitação de reserva viola as regras da fila."""


class ReservaDuplicadaError(ReservaNaoPermitidaError):
    """Lançada quando o usuário tenta reservar o mesmo livro mais de uma vez."""


class PrioridadeReservaError(RegraNegocioError):
    """Lançada quando outro usuário tenta emprestar livro reservado para o 1º da fila."""


class MultaInvalidaError(RegraNegocioError):
    """Lançada em operações inválidas de pagamento ou quitação de multas."""


# =============================================================================
# Funções Auxiliares de Validação
# =============================================================================


def _validar_texto_obrigatorio(valor: str, campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise ValidacaoError(f"O campo '{campo}' deve ser uma string não vazia.")
    return valor.strip()


def _validar_inteiro_positivo(valor: int, campo: str, minimo: int = 1) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < minimo:
        raise ValidacaoError(
            f"O campo '{campo}' deve ser um número inteiro maior ou igual a {minimo}."
        )
    return valor


def _validar_data(valor: Optional[date], campo: str) -> date:
    if valor is None:
        return date.today()
    if isinstance(valor, datetime) or not isinstance(valor, date):
        raise ValidacaoError(f"O campo '{campo}' deve ser uma instância de datetime.date.")
    return valor


def _validar_data_hora(valor: Optional[datetime], campo: str) -> datetime:
    if valor is None:
        return datetime.now()
    if not isinstance(valor, datetime):
        raise ValidacaoError(f"O campo '{campo}' deve ser uma instância de datetime.datetime.")
    return valor


def _converter_valor_monetario(
    valor: Union[Decimal, int, float, str], campo: str
) -> Decimal:
    if isinstance(valor, bool):
        raise ValidacaoError(f"O campo '{campo}' não aceita valores booleanos.")
    try:
        decimal_val = valor if isinstance(valor, Decimal) else Decimal(str(valor))
    except (InvalidOperation, ValueError) as exc:
        raise ValidacaoError(f"Valor monetário inválido para '{campo}': {valor!r}.") from exc

    if not decimal_val.is_finite():
        raise ValidacaoError(f"Valor monetário para '{campo}' deve ser finito.")

    return decimal_val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# =============================================================================
# Enumerações e Política de Multa Progressiva
# =============================================================================


class PerfilUsuario(Enum):
    """Perfis de usuários com seus respectivos limites e prazos de empréstimo."""

    ESTUDANTE = ("estudante", 3, 14)
    PROFESSOR = ("professor", 5, 30)
    COMUNIDADE = ("comunidade", 2, 7)

    def __init__(self, rotulo: str, limite_emprestimos: int, prazo_dias: int) -> None:
        self.rotulo = rotulo
        self.limite_emprestimos = limite_emprestimos
        self.prazo_dias = prazo_dias

    @classmethod
    def from_valor(cls, valor: Union[PerfilUsuario, str]) -> PerfilUsuario:
        if isinstance(valor, cls):
            return valor
        if isinstance(valor, str):
            normalizado = valor.strip().casefold()
            for perfil in cls:
                if perfil.rotulo == normalizado or perfil.name.casefold() == normalizado:
                    return perfil
        raise ValidacaoError(
            f"Perfil inválido: {valor!r}. Opções válidas: {[p.rotulo for p in cls]}."
        )


class StatusEmprestimo(Enum):
    """Ciclo de vida de um registro de empréstimo."""

    ATIVO = "ativo"
    DEVOLVIDO = "devolvido"


class StatusReserva(Enum):
    """Ciclo de vida de uma solicitação na fila de reserva."""

    ATIVA = "ativa"
    ATENDIDA = "atendida"
    CANCELADA = "cancelada"


@dataclass(frozen=True)
class FaixaMulta:
    """Representa uma faixa marginal do cálculo progressivo de multa diária."""

    ate_dia: Optional[int]
    valor_diario: Decimal

    def __post_init__(self) -> None:
        if self.ate_dia is not None:
            _validar_inteiro_positivo(self.ate_dia, "ate_dia", minimo=1)
        valor = _converter_valor_monetario(self.valor_diario, "valor_diario")
        if valor < Decimal("0.00"):
            raise ValidacaoError("O valor diário da faixa de multa não pode ser negativo.")
        object.__setattr__(self, "valor_diario", valor)


class PoliticaMultaProgressiva:
    """Calcula multas de atraso de forma progressiva por faixas crescentes de dias."""

    FAIXAS_PADRAO: Sequence[FaixaMulta] = (
        FaixaMulta(ate_dia=3, valor_diario=Decimal("2.00")),
        FaixaMulta(ate_dia=7, valor_diario=Decimal("3.50")),
        FaixaMulta(ate_dia=None, valor_diario=Decimal("5.00")),
    )

    def __init__(
        self,
        faixas: Optional[Sequence[FaixaMulta]] = None,
        teto_maximo: Optional[Union[Decimal, int, float, str]] = Decimal("100.00"),
    ) -> None:
        faixas_utilizadas = list(faixas) if faixas is not None else list(self.FAIXAS_PADRAO)
        if not faixas_utilizadas:
            raise ValidacaoError("A política de multa deve possuir ao menos uma faixa.")

        limite_anterior = 0
        for indice, faixa in enumerate(faixas_utilizadas):
            is_ultima = indice == len(faixas_utilizadas) - 1
            if faixa.ate_dia is None:
                if not is_ultima:
                    raise ValidacaoError(
                        "Apenas a última faixa de multa pode ter 'ate_dia=None'."
                    )
            else:
                if faixa.ate_dia <= limite_anterior:
                    raise ValidacaoError(
                        "Os limites 'ate_dia' das faixas de multa devem ser estritamente crescentes."
                    )
                limite_anterior = faixa.ate_dia

        if faixas_utilizadas[-1].ate_dia is not None:
            raise ValidacaoError(
                "A última faixa de multa deve possuir 'ate_dia=None' para cobrir atrasos longos."
            )

        self._faixas: tuple[FaixaMulta, ...] = tuple(faixas_utilizadas)

        if teto_maximo is None:
            self._teto_maximo: Optional[Decimal] = None
        else:
            teto = _converter_valor_monetario(teto_maximo, "teto_maximo")
            if teto < Decimal("0.00"):
                raise ValidacaoError("O teto máximo de multa não pode ser negativo.")
            self._teto_maximo = teto

    @property
    def faixas(self) -> tuple[FaixaMulta, ...]:
        return self._faixas

    @property
    def teto_maximo(self) -> Optional[Decimal]:
        return self._teto_maximo

    def calcular(self, dias_atraso: int) -> Decimal:
        """Calcula o valor total de multa para a quantidade de dias de atraso."""
        if isinstance(dias_atraso, bool) or not isinstance(dias_atraso, int) or dias_atraso < 0:
            raise ValidacaoError("A quantidade de dias de atraso deve ser um inteiro >= 0.")

        if dias_atraso == 0:
            return Decimal("0.00")

        total = Decimal("0.00")
        dia_anterior = 0

        for faixa in self._faixas:
            if dias_atraso <= dia_anterior:
                break
            limite_superior = faixa.ate_dia if faixa.ate_dia is not None else dias_atraso
            dias_na_faixa = min(dias_atraso, limite_superior) - dia_anterior
            if dias_na_faixa > 0:
                total += Decimal(dias_na_faixa) * faixa.valor_diario
            dia_anterior = limite_superior

        if self._teto_maximo is not None:
            total = min(total, self._teto_maximo)

        return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# =============================================================================
# Entidades e Objetos de Retorno
# =============================================================================


@dataclass
class Livro:
    """Representa um título catalogado no acervo da biblioteca."""

    isbn: str
    titulo: str
    autor: str
    ano_publicacao: int
    quantidade_exemplares: int
    exemplares_disponiveis: Optional[int] = None

    def __post_init__(self) -> None:
        self.isbn = _validar_texto_obrigatorio(self.isbn, "isbn")
        self.titulo = _validar_texto_obrigatorio(self.titulo, "titulo")
        self.autor = _validar_texto_obrigatorio(self.autor, "autor")
        self.ano_publicacao = _validar_inteiro_positivo(
            self.ano_publicacao, "ano_publicacao", minimo=1
        )
        if self.ano_publicacao > date.today().year + 1:
            raise ValidacaoError("O ano de publicação não pode ser muito superior ao ano atual.")
        self.quantidade_exemplares = _validar_inteiro_positivo(
            self.quantidade_exemplares, "quantidade_exemplares", minimo=1
        )
        if self.exemplares_disponiveis is None:
            self.exemplares_disponiveis = self.quantidade_exemplares
        else:
            if (
                isinstance(self.exemplares_disponiveis, bool)
                or not isinstance(self.exemplares_disponiveis, int)
                or not (0 <= self.exemplares_disponiveis <= self.quantidade_exemplares)
            ):
                raise ValidacaoError(
                    "exemplares_disponiveis deve estar entre 0 e quantidade_exemplares."
                )

    def decrementar_disponivel(self) -> None:
        if self.exemplares_disponiveis is None or self.exemplares_disponiveis <= 0:
            raise ExemplarIndisponivelError(
                f"Não há exemplares disponíveis para o livro '{self.titulo}' (ISBN {self.isbn})."
            )
        self.exemplares_disponiveis -= 1

    def incrementar_disponivel(self) -> None:
        if (
            self.exemplares_disponiveis is None
            or self.exemplares_disponiveis >= self.quantidade_exemplares
        ):
            raise RegraNegocioError(
                f"Estoque disponível do livro '{self.titulo}' já está no limite máximo."
            )
        self.exemplares_disponiveis += 1


@dataclass
class Usuario:
    """Representa um usuário cadastrado e seu saldo de multas."""

    identificador: str
    nome: str
    perfil: PerfilUsuario
    multas_pendentes: Decimal = field(default_factory=lambda: Decimal("0.00"))
    total_multas_quitadas: Decimal = field(default_factory=lambda: Decimal("0.00"))

    def __post_init__(self) -> None:
        self.identificador = _validar_texto_obrigatorio(self.identificador, "identificador")
        self.nome = _validar_texto_obrigatorio(self.nome, "nome")
        self.perfil = PerfilUsuario.from_valor(self.perfil)
        self.multas_pendentes = _converter_valor_monetario(
            self.multas_pendentes, "multas_pendentes"
        )
        self.total_multas_quitadas = _converter_valor_monetario(
            self.total_multas_quitadas, "total_multas_quitadas"
        )
        if self.multas_pendentes < Decimal("0.00") or self.total_multas_quitadas < Decimal("0.00"):
            raise ValidacaoError("Saldos de multa não podem ser negativos.")

    def adicionar_multa(self, valor: Decimal) -> None:
        valor_norm = _converter_valor_monetario(valor, "valor")
        if valor_norm <= Decimal("0.00"):
            raise ValidacaoError("O valor da multa adicionada deve ser positivo.")
        self.multas_pendentes = (self.multas_pendentes + valor_norm).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    def quitar_multa(self, valor: Decimal) -> None:
        valor_norm = _converter_valor_monetario(valor, "valor")
        if valor_norm <= Decimal("0.00"):
            raise MultaInvalidaError("O valor para quitação deve ser maior que zero.")
        if valor_norm > self.multas_pendentes:
            raise MultaInvalidaError(
                f"Valor informado (R$ {valor_norm}) excede as multas pendentes (R$ {self.multas_pendentes})."
            )
        self.multas_pendentes = (self.multas_pendentes - valor_norm).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        self.total_multas_quitadas = (self.total_multas_quitadas + valor_norm).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )


@dataclass
class Emprestimo:
    """Registro de empréstimo de um exemplar para um usuário."""

    id: str
    usuario_id: str
    isbn_livro: str
    data_emprestimo: date
    data_prevista_devolucao: date
    data_devolucao_efetiva: Optional[date] = None
    multa_aplicada: Decimal = field(default_factory=lambda: Decimal("0.00"))
    status: StatusEmprestimo = StatusEmprestimo.ATIVO

    @property
    def esta_ativo(self) -> bool:
        return self.status == StatusEmprestimo.ATIVO

    def encerrar(self, data_devolucao: date, multa: Decimal) -> None:
        if not self.esta_ativo:
            raise EmprestimoJaDevolvidoError(f"Empréstimo '{self.id}' já foi devolvido.")
        self.data_devolucao_efetiva = data_devolucao
        self.multa_aplicada = _converter_valor_monetario(multa, "multa")
        self.status = StatusEmprestimo.DEVOLVIDO


@dataclass
class Reserva:
    """Registro de entrada na fila de reserva FIFO de um livro."""

    id: str
    usuario_id: str
    isbn_livro: str
    criada_em: datetime
    status: StatusReserva = StatusReserva.ATIVA

    @property
    def esta_ativa(self) -> bool:
        return self.status == StatusReserva.ATIVA


@dataclass(frozen=True)
class ResultadoDevolucao:
    """Resumo estruturado retornado ao concluir uma devolução."""

    emprestimo: Emprestimo
    dias_atraso: int
    multa_aplicada: Decimal
    multa_pendente_total_usuario: Decimal
    proximo_usuario_fila_reserva: Optional[str]


@dataclass(frozen=True)
class ResumoMultas:
    """Visão consolidada da situação financeira de multas de um usuário."""

    usuario_id: str
    multas_pendentes: Decimal
    total_multas_quitadas: Decimal
    bloqueado_para_emprestimo: bool


@dataclass(frozen=True)
class ComprovanteQuitacao:
    """Comprovante retornado após pagamento total ou parcial de multas."""

    usuario_id: str
    valor_pago: Decimal
    saldo_restante: Decimal
    bloqueado_para_emprestimo: bool


# =============================================================================
# Serviço Principal: Biblioteca
# =============================================================================


class Biblioteca:
    """Gerencia acervo, usuários, empréstimos, devoluções, reservas FIFO e multas."""

    def __init__(
        self,
        politica_multa: Optional[PoliticaMultaProgressiva] = None,
        limite_multa_bloqueio: Union[Decimal, int, float, str] = Decimal("0.00"),
    ) -> None:
        if politica_multa is not None and not isinstance(politica_multa, PoliticaMultaProgressiva):
            raise ValidacaoError(
                "politica_multa deve ser uma instância de PoliticaMultaProgressiva."
            )
        limite = _converter_valor_monetario(limite_multa_bloqueio, "limite_multa_bloqueio")
        if limite < Decimal("0.00"):
            raise ValidacaoError("O limite de multa para bloqueio não pode ser negativo.")

        self._politica_multa = politica_multa or PoliticaMultaProgressiva()
        self._limite_multa_bloqueio = limite

        self._livros: Dict[str, Livro] = {}
        self._usuarios: Dict[str, Usuario] = {}
        self._emprestimos: Dict[str, Emprestimo] = {}
        self._reservas: Dict[str, Reserva] = {}
        self._filas_reserva: Dict[str, Deque[str]] = {}

    # -------------------------------------------------------------------------
    # Cadastro e Consulta de Livros e Usuários
    # -------------------------------------------------------------------------

    def cadastrar_livro(
        self,
        isbn: str,
        titulo: str,
        autor: str,
        ano_publicacao: int,
        quantidade_exemplares: int,
    ) -> Livro:
        livro = Livro(
            isbn=isbn,
            titulo=titulo,
            autor=autor,
            ano_publicacao=ano_publicacao,
            quantidade_exemplares=quantidade_exemplares,
        )
        if livro.isbn in self._livros:
            raise EntidadeJaExisteError(f"Já existe um livro cadastrado com o ISBN '{livro.isbn}'.")

        self._livros[livro.isbn] = livro
        self._filas_reserva[livro.isbn] = deque()
        return livro

    def buscar_livro_por_isbn(self, isbn: str) -> Optional[Livro]:
        isbn_limpo = _validar_texto_obrigatorio(isbn, "isbn")
        return self._livros.get(isbn_limpo)

    def buscar_livros_por_titulo(self, termo: str) -> List[Livro]:
        termo_norm = _validar_texto_obrigatorio(termo, "termo").casefold()
        return [
            livro for livro in self._livros.values() if termo_norm in livro.titulo.casefold()
        ]

    def buscar_livros_por_autor(self, termo: str) -> List[Livro]:
        termo_norm = _validar_texto_obrigatorio(termo, "termo").casefold()
        return [
            livro for livro in self._livros.values() if termo_norm in livro.autor.casefold()
        ]

    def cadastrar_usuario(
        self,
        identificador: str,
        nome: str,
        perfil: Union[PerfilUsuario, str],
    ) -> Usuario:
        usuario = Usuario(identificador=identificador, nome=nome, perfil=perfil)
        if usuario.identificador in self._usuarios:
            raise EntidadeJaExisteError(
                f"Já existe um usuário cadastrado com o identificador '{usuario.identificador}'."
            )
        self._usuarios[usuario.identificador] = usuario
        return usuario

    def obter_usuario(self, identificador: str) -> Usuario:
        return self._obter_usuario_ou_erro(identificador)

    # -------------------------------------------------------------------------
    # Controle de Empréstimos e Devoluções
    # -------------------------------------------------------------------------

    def realizar_emprestimo(
        self,
        usuario_id: str,
        isbn: str,
        data_emprestimo: Optional[date] = None,
    ) -> Emprestimo:
        usuario = self._obter_usuario_ou_erro(usuario_id)
        livro = self._obter_livro_ou_erro(isbn)
        data_inicio = _validar_data(data_emprestimo, "data_emprestimo")

        self._validar_elegibilidade_emprestimo(usuario, livro)

        fila = self._filas_reserva[livro.isbn]
        if fila:
            reserva_id = fila.popleft()
            self._reservas[reserva_id].status = StatusReserva.ATENDIDA

        livro.decrementar_disponivel()

        data_prevista = data_inicio + timedelta(days=usuario.perfil.prazo_dias)
        emprestimo = Emprestimo(
            id=str(uuid.uuid4()),
            usuario_id=usuario.identificador,
            isbn_livro=livro.isbn,
            data_emprestimo=data_inicio,
            data_prevista_devolucao=data_prevista,
        )
        self._emprestimos[emprestimo.id] = emprestimo
        return emprestimo

    def registrar_devolucao(
        self,
        emprestimo_id: str,
        data_devolucao: Optional[date] = None,
    ) -> ResultadoDevolucao:
        emp_id = _validar_texto_obrigatorio(emprestimo_id, "emprestimo_id")
        emprestimo = self._emprestimos.get(emp_id)
        if emprestimo is None:
            raise EmprestimoNaoEncontradoError(f"Empréstimo '{emp_id}' não encontrado.")
        if not emprestimo.esta_ativo:
            raise EmprestimoJaDevolvidoError(f"Empréstimo '{emp_id}' já foi encerrado.")

        data_efetiva = _validar_data(data_devolucao, "data_devolucao")
        if data_efetiva < emprestimo.data_emprestimo:
            raise ValidacaoError(
                "A data de devolução não pode ser anterior à data do empréstimo."
            )

        dias_atraso = max(0, (data_efetiva - emprestimo.data_prevista_devolucao).days)
        multa = self._politica_multa.calcular(dias_atraso)

        usuario = self._usuarios[emprestimo.usuario_id]
        livro = self._livros[emprestimo.isbn_livro]

        emprestimo.encerrar(data_devolucao=data_efetiva, multa=multa)
        if multa > Decimal("0.00"):
            usuario.adicionar_multa(multa)
        livro.incrementar_disponivel()

        fila = self._filas_reserva[livro.isbn]
        proximo_usuario = self._reservas[fila[0]].usuario_id if fila else None

        return ResultadoDevolucao(
            emprestimo=emprestimo,
            dias_atraso=dias_atraso,
            multa_aplicada=multa,
            multa_pendente_total_usuario=usuario.multas_pendentes,
            proximo_usuario_fila_reserva=proximo_usuario,
        )

    def listar_emprestimos_ativos(self, usuario_id: Optional[str] = None) -> List[Emprestimo]:
        if usuario_id is None:
            return [emp for emp in self._emprestimos.values() if emp.esta_ativo]
        usuario = self._obter_usuario_ou_erro(usuario_id)
        return self._emprestimos_ativos_do_usuario(usuario.identificador)

    # -------------------------------------------------------------------------
    # Fila de Reserva (FIFO)
    # -------------------------------------------------------------------------

    def reservar_livro(
        self,
        usuario_id: str,
        isbn: str,
        criada_em: Optional[datetime] = None,
    ) -> Reserva:
        usuario = self._obter_usuario_ou_erro(usuario_id)
        livro = self._obter_livro_ou_erro(isbn)
        momento = _validar_data_hora(criada_em, "criada_em")

        fila = self._filas_reserva[livro.isbn]
        assert livro.exemplares_disponiveis is not None
        if livro.exemplares_disponiveis > len(fila):
            raise ReservaNaoPermitidaError(
                f"O livro '{livro.titulo}' possui exemplares disponíveis para empréstimo imediato."
            )

        if self._usuario_possui_emprestimo_ativo_do_livro(usuario.identificador, livro.isbn):
            raise ReservaNaoPermitidaError(
                f"O usuário '{usuario.identificador}' já possui um empréstimo ativo deste livro."
            )

        if any(self._reservas[rid].usuario_id == usuario.identificador for rid in fila):
            raise ReservaDuplicadaError(
                f"O usuário '{usuario.identificador}' já possui reserva ativa para o ISBN '{livro.isbn}'."
            )

        reserva = Reserva(
            id=str(uuid.uuid4()),
            usuario_id=usuario.identificador,
            isbn_livro=livro.isbn,
            criada_em=momento,
        )
        self._reservas[reserva.id] = reserva
        fila.append(reserva.id)
        return reserva

    def cancelar_reserva(self, usuario_id: str, isbn: str) -> Reserva:
        usuario = self._obter_usuario_ou_erro(usuario_id)
        livro = self._obter_livro_ou_erro(isbn)
        fila = self._filas_reserva[livro.isbn]

        reserva_id_alvo: Optional[str] = None
        for reserva_id in fila:
            if self._reservas[reserva_id].usuario_id == usuario.identificador:
                reserva_id_alvo = reserva_id
                break

        if reserva_id_alvo is None:
            raise ReservaNaoEncontradaError(
                f"Não existe reserva ativa do usuário '{usuario.identificador}' para o ISBN '{livro.isbn}'."
            )

        fila.remove(reserva_id_alvo)
        reserva = self._reservas[reserva_id_alvo]
        reserva.status = StatusReserva.CANCELADA
        return reserva

    def listar_fila_reservas(self, isbn: str) -> List[Reserva]:
        livro = self._obter_livro_ou_erro(isbn)
        return [self._reservas[rid] for rid in self._filas_reserva[livro.isbn]]

    # -------------------------------------------------------------------------
    # Consulta e Quitação de Multas
    # -------------------------------------------------------------------------

    def consultar_multas(self, usuario_id: str) -> ResumoMultas:
        usuario = self._obter_usuario_ou_erro(usuario_id)
        return ResumoMultas(
            usuario_id=usuario.identificador,
            multas_pendentes=usuario.multas_pendentes,
            total_multas_quitadas=usuario.total_multas_quitadas,
            bloqueado_para_emprestimo=self._usuario_bloqueado_por_multa(usuario),
        )

    def quitar_multas(
        self,
        usuario_id: str,
        valor: Optional[Union[Decimal, int, float, str]] = None,
    ) -> ComprovanteQuitacao:
        usuario = self._obter_usuario_ou_erro(usuario_id)

        if valor is None:
            valor_pago = usuario.multas_pendentes
        else:
            valor_pago = _converter_valor_monetario(valor, "valor")
            if valor_pago <= Decimal("0.00"):
                raise MultaInvalidaError("O valor de quitação informado deve ser maior que zero.")
            if valor_pago > usuario.multas_pendentes:
                raise MultaInvalidaError(
                    f"Valor informado (R$ {valor_pago}) supera o saldo devedor (R$ {usuario.multas_pendentes})."
                )

        if valor_pago > Decimal("0.00"):
            usuario.quitar_multa(valor_pago)

        return ComprovanteQuitacao(
            usuario_id=usuario.identificador,
            valor_pago=valor_pago,
            saldo_restante=usuario.multas_pendentes,
            bloqueado_para_emprestimo=self._usuario_bloqueado_por_multa(usuario),
        )

    # -------------------------------------------------------------------------
    # Métodos Auxiliares Internos
    # -------------------------------------------------------------------------

    def _obter_livro_ou_erro(self, isbn: str) -> Livro:
        isbn_limpo = _validar_texto_obrigatorio(isbn, "isbn")
        livro = self._livros.get(isbn_limpo)
        if livro is None:
            raise LivroNaoEncontradoError(f"Livro com ISBN '{isbn_limpo}' não encontrado.")
        return livro

    def _obter_usuario_ou_erro(self, usuario_id: str) -> Usuario:
        id_limpo = _validar_texto_obrigatorio(usuario_id, "usuario_id")
        usuario = self._usuarios.get(id_limpo)
        if usuario is None:
            raise UsuarioNaoEncontradoError(f"Usuário '{id_limpo}' não encontrado.")
        return usuario

    def _emprestimos_ativos_do_usuario(self, usuario_id: str) -> List[Emprestimo]:
        return [
            emp
            for emp in self._emprestimos.values()
            if emp.usuario_id == usuario_id and emp.esta_ativo
        ]

    def _usuario_possui_emprestimo_ativo_do_livro(self, usuario_id: str, isbn: str) -> bool:
        return any(
            emp.usuario_id == usuario_id and emp.isbn_livro == isbn and emp.esta_ativo
            for emp in self._emprestimos.values()
        )

    def _usuario_bloqueado_por_multa(self, usuario: Usuario) -> bool:
        return usuario.multas_pendentes > self._limite_multa_bloqueio

    def _validar_elegibilidade_emprestimo(self, usuario: Usuario, livro: Livro) -> None:
        if self._usuario_bloqueado_por_multa(usuario):
            raise UsuarioComMultaPendenteError(
                f"Usuário '{usuario.identificador}' possui R$ {usuario.multas_pendentes} "
                "em multas pendentes."
            )

        ativos = self._emprestimos_ativos_do_usuario(usuario.identificador)
        if len(ativos) >= usuario.perfil.limite_emprestimos:
            raise LimiteEmprestimosAtingidoError(
                f"Usuário '{usuario.identificador}' atingiu o limite de "
                f"{usuario.perfil.limite_emprestimos} empréstimo(s) do perfil {usuario.perfil.rotulo}."
            )

        if livro.exemplares_disponiveis is None or livro.exemplares_disponiveis <= 0:
            raise ExemplarIndisponivelError(
                f"Não há exemplares disponíveis do livro '{livro.titulo}' (ISBN {livro.isbn})."
            )

        fila = self._filas_reserva[livro.isbn]
        if fila:
            primeira_reserva = self._reservas[fila[0]]
            if primeira_reserva.usuario_id != usuario.identificador:
                raise PrioridadeReservaError(
                    f"O livro '{livro.titulo}' possui fila de reserva ativa; "
                    f"apenas o primeiro usuário da fila ('{primeira_reserva.usuario_id}') "
                    "tem prioridade para este empréstimo."
                )


# =============================================================================
# Demonstração Executável
# =============================================================================

if __name__ == "__main__":
    biblioteca = Biblioteca()

    # 1. Cadastro de livros e usuários
    biblioteca.cadastrar_livro(
        isbn="978-85-7522-563-9",
        titulo="Python Fluente",
        autor="Luciano Ramalho",
        ano_publicacao=2015,
        quantidade_exemplares=1,
    )
    biblioteca.cadastrar_livro(
        isbn="978-01-3235-088-4",
        titulo="Código Limpo",
        autor="Robert C. Martin",
        ano_publicacao=2009,
        quantidade_exemplares=2,
    )

    biblioteca.cadastrar_usuario("u1", "Ana Silva", PerfilUsuario.ESTUDANTE)
    biblioteca.cadastrar_usuario("u2", "Carlos Souza", PerfilUsuario.PROFESSOR)
    biblioteca.cadastrar_usuario("u3", "Mariana Lima", "comunidade")

    # Consultas de acervo
    assert biblioteca.buscar_livro_por_isbn("978-85-7522-563-9") is not None
    assert len(biblioteca.buscar_livros_por_titulo("python")) == 1
    assert len(biblioteca.buscar_livros_por_autor("martin")) == 1

    # 2. Empréstimo e fila de reserva FIFO
    data_emp = date(2026, 1, 10)
    emp_ana = biblioteca.realizar_emprestimo("u1", "978-85-7522-563-9", data_emprestimo=data_emp)

    biblioteca.reservar_livro("u2", "978-85-7522-563-9")
    biblioteca.reservar_livro("u3", "978-85-7522-563-9")

    # 3. Devolução com 5 dias de atraso (3*2.00 + 2*3.50 = R$ 13.00)
    data_dev = emp_ana.data_prevista_devolucao + timedelta(days=5)
    resultado = biblioteca.registrar_devolucao(emp_ana.id, data_devolucao=data_dev)
    assert resultado.dias_atraso == 5
    assert resultado.multa_aplicada == Decimal("13.00")
    assert resultado.proximo_usuario_fila_reserva == "u2"

    # 4. Prioridade da fila na retirada e bloqueio por multa pendente
    try:
        biblioteca.realizar_emprestimo("u3", "978-85-7522-563-9")
    except PrioridadeReservaError:
        pass

    try:
        biblioteca.realizar_emprestimo("u1", "978-01-3235-088-4")
    except UsuarioComMultaPendenteError:
        pass

    # 5. Quitação de multa e atendimento da reserva prioritária
    comprovante = biblioteca.quitar_multas("u1")
    assert comprovante.valor_pago == Decimal("13.00")
    assert not comprovante.bloqueado_para_emprestimo

    emp_carlos = biblioteca.realizar_emprestimo("u2", "978-85-7522-563-9")
    assert emp_carlos.esta_ativo

    reserva_cancelada = biblioteca.cancelar_reserva("u3", "978-85-7522-563-9")
    assert reserva_cancelada.status == StatusReserva.CANCELADA

    print("Todas as verificações do sistema de Gestão de Biblioteca foram concluídas com sucesso.")
