from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from typing import Deque, Dict, List, Optional, Sequence, Tuple, Union
import unicodedata


# =============================================================================
# Utilitários de validação e normalização
# =============================================================================


def _normalizar_isbn(isbn: str) -> str:
    if not isinstance(isbn, str):
        raise ErroValidacao("O ISBN deve ser uma string.")
    normalizado = "".join(
        ch for ch in isbn.strip() if ch not in {"-", " ", "\t", "\n"}
    ).upper()
    if not normalizado:
        raise ErroValidacao("O ISBN não pode ser vazio.")
    return normalizado


def _normalizar_texto_busca(texto: str) -> str:
    if not isinstance(texto, str):
        raise ErroValidacao("O termo de busca deve ser uma string.")
    decomposto = unicodedata.normalize("NFKD", texto.strip())
    sem_acentos = "".join(
        ch for ch in decomposto if not unicodedata.combining(ch)
    )
    return " ".join(sem_acentos.casefold().split())


def _validar_texto_nao_vazio(valor: str, nome_campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise ErroValidacao(f"O campo '{nome_campo}' deve ser uma string não vazia.")
    return valor.strip()


def _validar_inteiro(valor: int, nome_campo: str, minimo: int = 1) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ErroValidacao(f"O campo '{nome_campo}' deve ser um número inteiro.")
    if valor < minimo:
        raise ErroValidacao(
            f"O campo '{nome_campo}' deve ser maior ou igual a {minimo}."
        )
    return valor


def _para_decimal(
    valor: Union[Decimal, int, float, str], nome_campo: str
) -> Decimal:
    if isinstance(valor, bool):
        raise ErroValidacao(f"O campo '{nome_campo}' não aceita valores booleanos.")
    try:
        if isinstance(valor, Decimal):
            resultado = valor
        elif isinstance(valor, (int, float, str)):
            resultado = Decimal(str(valor))
        else:
            raise ErroValidacao(
                f"Tipo inválido para o campo '{nome_campo}'."
            )
    except InvalidOperation as exc:
        raise ErroValidacao(
            f"Valor numérico inválido para o campo '{nome_campo}'."
        ) from exc

    if not resultado.is_finite():
        raise ErroValidacao(f"O campo '{nome_campo}' deve ser um número finito.")
    return resultado


def _quantizar_moeda(valor: Decimal) -> Decimal:
    return valor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _normalizar_data(valor: Optional[date]) -> date:
    if valor is None:
        return date.today()
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    raise ErroValidacao("Data inválida: esperado um objeto datetime.date.")


# =============================================================================
# Exceções de domínio
# =============================================================================


class BibliotecaError(Exception):
    """Exceção base para erros do sistema de gestão de biblioteca."""


class ErroValidacao(BibliotecaError, ValueError):
    """Erro de validação de dados de entrada ou invariantes."""


class LivroJaCadastradoError(BibliotecaError, ValueError):
    """Lançada quando há tentativa de cadastrar um ISBN já existente."""


class LivroNaoEncontradoError(BibliotecaError, LookupError):
    """Lançada quando o livro solicitado não está cadastrado."""


class UsuarioJaCadastradoError(BibliotecaError, ValueError):
    """Lançada quando há tentativa de cadastrar um identificador de usuário duplicado."""


class UsuarioNaoEncontradoError(BibliotecaError, LookupError):
    """Lançada quando o usuário solicitado não está cadastrado."""


class PerfilInvalidoError(ErroValidacao):
    """Lançada quando o perfil informado não existe no sistema."""


class EmprestimoNaoEncontradoError(BibliotecaError, LookupError):
    """Lançada quando o empréstimo solicitado não é encontrado."""


class EmprestimoJaDevolvidoError(BibliotecaError, ValueError):
    """Lançada ao tentar devolver um empréstimo já encerrado."""


class LimiteEmprestimosExcedidoError(BibliotecaError):
    """Lançada quando o usuário atingiu o limite de empréstimos do seu perfil."""


class MultaPendenteError(BibliotecaError):
    """Lançada quando o usuário possui multas pendentes que bloqueiam empréstimos."""


class LivroIndisponivelError(BibliotecaError):
    """Lançada quando não há exemplares disponíveis para empréstimo."""


class PrioridadeReservaError(BibliotecaError):
    """Lançada quando um exemplar devolvido é restrito ao primeiro da fila de reserva."""


class ReservaDuplicadaError(BibliotecaError, ValueError):
    """Lançada quando o usuário já possui reserva ativa para o mesmo livro."""


class LivroJaEmprestadoAoUsuarioError(BibliotecaError, ValueError):
    """Lançada quando o usuário tenta reservar um livro já emprestado a ele."""


class LivroDisponivelParaEmprestimoError(BibliotecaError, ValueError):
    """Lançada quando há exemplar livre disponível e a reserva não se aplica."""


class ReservaNaoEncontradaError(BibliotecaError, LookupError):
    """Lançada quando a reserva solicitada não existe."""


class ReservaJaEncerradaError(BibliotecaError, ValueError):
    """Lançada ao tentar alterar ou cancelar uma reserva já finalizada."""


class SemMultasPendentesError(BibliotecaError, ValueError):
    """Lançada ao tentar quitar multas quando não há saldo pendente."""


class ValorPagamentoInvalidoError(ErroValidacao):
    """Lançada quando o valor informado para pagamento de multa é inválido."""


# =============================================================================
# Enumerações e objetos de valor
# =============================================================================


class PerfilUsuario(str, Enum):
    """Perfis padrão de usuários da biblioteca."""

    ESTUDANTE = "estudante"
    PROFESSOR = "professor"
    COMUNIDADE = "comunidade"

    def __str__(self) -> str:
        return self.value


class StatusEmprestimo(str, Enum):
    """Estados possíveis de um empréstimo."""

    ATIVO = "ativo"
    DEVOLVIDO = "devolvido"

    def __str__(self) -> str:
        return self.value


class StatusReserva(str, Enum):
    """Estados possíveis de uma reserva na fila."""

    ATIVA = "ativa"
    ATENDIDA = "atendida"
    CANCELADA = "cancelada"

    def __str__(self) -> str:
        return self.value


class TipoLancamentoMulta(str, Enum):
    """Tipos de movimentação financeira no extrato de multas do usuário."""

    MULTA_ATRASO = "multa_atraso"
    PAGAMENTO = "pagamento"

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class RegraPerfil:
    """Define o limite de empréstimos simultâneos e o prazo em dias de um perfil."""

    nome: str
    limite_emprestimos: int
    prazo_dias: int

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "nome", _validar_texto_nao_vazio(self.nome, "nome")
        )
        object.__setattr__(
            self,
            "limite_emprestimos",
            _validar_inteiro(self.limite_emprestimos, "limite_emprestimos", minimo=1),
        )
        object.__setattr__(
            self,
            "prazo_dias",
            _validar_inteiro(self.prazo_dias, "prazo_dias", minimo=1),
        )


@dataclass(frozen=True)
class LancamentoMulta:
    """Registro imutável de aplicação ou quitação de multa."""

    tipo: TipoLancamentoMulta
    valor: Decimal
    data: date
    descricao: str
    saldo_apos: Decimal


@dataclass(frozen=True)
class FaixaMulta:
    """Faixa progressiva de cobrança diária por atraso."""

    ate_dia: Optional[int]
    valor_diario: Decimal

    def __post_init__(self) -> None:
        if self.ate_dia is not None:
            object.__setattr__(
                self, "ate_dia", _validar_inteiro(self.ate_dia, "ate_dia", minimo=1)
            )
        valor = _para_decimal(self.valor_diario, "valor_diario")
        if valor < Decimal("0.00"):
            raise ErroValidacao("O valor diário da faixa de multa não pode ser negativo.")
        object.__setattr__(self, "valor_diario", valor)


class CalculadoraMultaProgressiva:
    """Calcula multas de atraso de forma progressiva por faixas de dias e teto opcional."""

    FAIXAS_PADRAO: Tuple[FaixaMulta, ...] = (
        FaixaMulta(ate_dia=3, valor_diario=Decimal("1.00")),
        FaixaMulta(ate_dia=10, valor_diario=Decimal("2.50")),
        FaixaMulta(ate_dia=None, valor_diario=Decimal("5.00")),
    )

    def __init__(
        self,
        faixas: Optional[Sequence[FaixaMulta]] = None,
        teto_maximo: Optional[Union[Decimal, int, float, str]] = Decimal("100.00"),
    ) -> None:
        faixas_utilizadas = tuple(faixas) if faixas is not None else self.FAIXAS_PADRAO
        if not faixas_utilizadas:
            raise ErroValidacao("Deve ser informada ao menos uma faixa de multa.")

        limite_anterior = 0
        for indice, faixa in enumerate(faixas_utilizadas):
            eh_ultima = indice == len(faixas_utilizadas) - 1
            if faixa.ate_dia is None:
                if not eh_ultima:
                    raise ErroValidacao(
                        "Apenas a última faixa de multa pode ter 'ate_dia=None'."
                    )
            else:
                if faixa.ate_dia <= limite_anterior:
                    raise ErroValidacao(
                        "Os limites 'ate_dia' das faixas devem ser estritamente crescentes."
                    )
                limite_anterior = faixa.ate_dia

        if faixas_utilizadas[-1].ate_dia is not None:
            raise ErroValidacao(
                "A última faixa deve definir 'ate_dia=None' para cobrir atrasos longos."
            )

        teto_decimal: Optional[Decimal] = None
        if teto_maximo is not None:
            teto_decimal = _quantizar_moeda(_para_decimal(teto_maximo, "teto_maximo"))
            if teto_decimal < Decimal("0.00"):
                raise ErroValidacao("O teto máximo de multa não pode ser negativo.")

        self._faixas: Tuple[FaixaMulta, ...] = faixas_utilizadas
        self._teto_maximo: Optional[Decimal] = teto_decimal

    @property
    def faixas(self) -> Tuple[FaixaMulta, ...]:
        return self._faixas

    @property
    def teto_maximo(self) -> Optional[Decimal]:
        return self._teto_maximo

    def calcular(self, dias_atraso: int) -> Decimal:
        """Calcula o valor progressivo da multa para a quantidade de dias em atraso."""
        dias = _validar_inteiro(dias_atraso, "dias_atraso", minimo=0)
        if dias == 0:
            return Decimal("0.00")

        total = Decimal("0.00")
        dia_anterior = 0

        for faixa in self._faixas:
            if faixa.ate_dia is None:
                dias_na_faixa = dias - dia_anterior
                total += Decimal(dias_na_faixa) * faixa.valor_diario
                break

            limite_superior = min(dias, faixa.ate_dia)
            dias_na_faixa = limite_superior - dia_anterior
            if dias_na_faixa > 0:
                total += Decimal(dias_na_faixa) * faixa.valor_diario

            dia_anterior = faixa.ate_dia
            if dias <= faixa.ate_dia:
                break

        if self._teto_maximo is not None and total > self._teto_maximo:
            total = self._teto_maximo

        return _quantizar_moeda(total)


# =============================================================================
# Entidades de domínio
# =============================================================================


class Livro:
    """Representa um título catalogado na biblioteca e seu estoque de exemplares."""

    def __init__(
        self,
        isbn: str,
        titulo: str,
        autor: str,
        ano_publicacao: int,
        quantidade_exemplares: int,
    ) -> None:
        self._isbn_normalizado = _normalizar_isbn(isbn)
        self._isbn = isbn.strip()
        self._titulo = _validar_texto_nao_vazio(titulo, "titulo")
        self._autor = _validar_texto_nao_vazio(autor, "autor")
        self._ano_publicacao = _validar_inteiro(
            ano_publicacao, "ano_publicacao", minimo=1
        )
        total = _validar_inteiro(
            quantidade_exemplares, "quantidade_exemplares", minimo=1
        )
        self._total_exemplares = total
        self._exemplares_disponiveis = total

    @property
    def isbn(self) -> str:
        return self._isbn

    @property
    def isbn_normalizado(self) -> str:
        return self._isbn_normalizado

    @property
    def titulo(self) -> str:
        return self._titulo

    @property
    def autor(self) -> str:
        return self._autor

    @property
    def ano_publicacao(self) -> int:
        return self._ano_publicacao

    @property
    def total_exemplares(self) -> int:
        return self._total_exemplares

    @property
    def exemplares_disponiveis(self) -> int:
        return self._exemplares_disponiveis

    @property
    def exemplares_emprestados(self) -> int:
        return self._total_exemplares - self._exemplares_disponiveis

    @property
    def possui_exemplares_disponiveis(self) -> bool:
        return self._exemplares_disponiveis > 0

    def _decrementar_disponiveis(self) -> None:
        if self._exemplares_disponiveis <= 0:
            raise LivroIndisponivelError(
                f"Não há exemplares disponíveis para o livro '{self._titulo}'."
            )
        self._exemplares_disponiveis -= 1

    def _incrementar_disponiveis(self) -> None:
        if self._exemplares_disponiveis >= self._total_exemplares:
            raise ErroValidacao(
                f"Todos os exemplares de '{self._titulo}' já estão disponíveis."
            )
        self._exemplares_disponiveis += 1

    def _adicionar_exemplares(self, quantidade: int) -> None:
        qtd = _validar_inteiro(quantidade, "quantidade", minimo=1)
        self._total_exemplares += qtd
        self._exemplares_disponiveis += qtd

    def __repr__(self) -> str:
        return (
            f"Livro(isbn={self._isbn!r}, titulo={self._titulo!r}, "
            f"autor={self._autor!r}, ano={self._ano_publicacao}, "
            f"disponiveis={self._exemplares_disponiveis}/{self._total_exemplares})"
        )


class Usuario:
    """Representa um usuário cadastrado e sua situação cadastral e financeira."""

    def __init__(
        self,
        identificador: str,
        nome: str,
        perfil: Union[PerfilUsuario, str],
        regra_perfil: RegraPerfil,
    ) -> None:
        self._identificador = _validar_texto_nao_vazio(
            identificador, "identificador"
        )
        self._nome = _validar_texto_nao_vazio(nome, "nome")
        self._perfil = perfil
        self._regra_perfil = regra_perfil
        self._multas_pendentes = Decimal("0.00")
        self._historico_multas: List[LancamentoMulta] = []

    @property
    def identificador(self) -> str:
        return self._identificador

    @property
    def nome(self) -> str:
        return self._nome

    @property
    def perfil(self) -> Union[PerfilUsuario, str]:
        return self._perfil

    @property
    def regra_perfil(self) -> RegraPerfil:
        return self._regra_perfil

    @property
    def limite_emprestimos(self) -> int:
        return self._regra_perfil.limite_emprestimos

    @property
    def prazo_emprestimo_dias(self) -> int:
        return self._regra_perfil.prazo_dias

    @property
    def multas_pendentes(self) -> Decimal:
        return self._multas_pendentes

    @property
    def historico_multas(self) -> Tuple[LancamentoMulta, ...]:
        return tuple(self._historico_multas)

    def _registrar_multa(self, valor: Decimal, data: date, descricao: str) -> None:
        valor_q = _quantizar_moeda(_para_decimal(valor, "valor"))
        if valor_q <= Decimal("0.00"):
            raise ErroValidacao("O valor da multa aplicada deve ser positivo.")
        self._multas_pendentes = _quantizar_moeda(self._multas_pendentes + valor_q)
        self._historico_multas.append(
            LancamentoMulta(
                tipo=TipoLancamentoMulta.MULTA_ATRASO,
                valor=valor_q,
                data=data,
                descricao=descricao,
                saldo_apos=self._multas_pendentes,
            )
        )

    def _registrar_pagamento(
        self, valor: Decimal, data: date, descricao: str
    ) -> Decimal:
        valor_q = _quantizar_moeda(_para_decimal(valor, "valor"))
        if valor_q <= Decimal("0.00"):
            raise ValorPagamentoInvalidoError(
                "O valor do pagamento deve ser maior que zero."
            )
        if valor_q > self._multas_pendentes:
            raise ValorPagamentoInvalidoError(
                f"O valor informado (R$ {valor_q}) excede o saldo pendente "
                f"(R$ {self._multas_pendentes})."
            )
        self._multas_pendentes = _quantizar_moeda(self._multas_pendentes - valor_q)
        self._historico_multas.append(
            LancamentoMulta(
                tipo=TipoLancamentoMulta.PAGAMENTO,
                valor=valor_q,
                data=data,
                descricao=descricao,
                saldo_apos=self._multas_pendentes,
            )
        )
        return self._multas_pendentes

    def __repr__(self) -> str:
        return (
            f"Usuario(identificador={self._identificador!r}, nome={self._nome!r}, "
            f"perfil={str(self._perfil)!r}, multas_pendentes={self._multas_pendentes!r})"
        )


class Emprestimo:
    """Representa o empréstimo de um exemplar a um usuário."""

    def __init__(
        self,
        id_emprestimo: str,
        isbn_livro: str,
        id_usuario: str,
        data_emprestimo: date,
        data_prevista_devolucao: date,
    ) -> None:
        self._id_emprestimo = _validar_texto_nao_vazio(id_emprestimo, "id_emprestimo")
        self._isbn_livro = _validar_texto_nao_vazio(isbn_livro, "isbn_livro")
        self._id_usuario = _validar_texto_nao_vazio(id_usuario, "id_usuario")
        self._data_emprestimo = data_emprestimo
        self._data_prevista_devolucao = data_prevista_devolucao
        self._data_devolucao: Optional[date] = None
        self._status = StatusEmprestimo.ATIVO
        self._multa_gerada = Decimal("0.00")

    @property
    def id_emprestimo(self) -> str:
        return self._id_emprestimo

    @property
    def isbn_livro(self) -> str:
        return self._isbn_livro

    @property
    def id_usuario(self) -> str:
        return self._id_usuario

    @property
    def data_emprestimo(self) -> date:
        return self._data_emprestimo

    @property
    def data_prevista_devolucao(self) -> date:
        return self._data_prevista_devolucao

    @property
    def data_devolucao(self) -> Optional[date]:
        return self._data_devolucao

    @property
    def status(self) -> StatusEmprestimo:
        return self._status

    @property
    def multa_gerada(self) -> Decimal:
        return self._multa_gerada

    @property
    def ativo(self) -> bool:
        return self._status == StatusEmprestimo.ATIVO

    def dias_atraso(self, data_referencia: Optional[date] = None) -> int:
        """Retorna a quantidade de dias em atraso na devolução ou até a data informada."""
        referencia = (
            self._data_devolucao
            if self._data_devolucao is not None
            else _normalizar_data(data_referencia)
        )
        return max(0, (referencia - self._data_prevista_devolucao).days)

    def _encerrar(self, data_devolucao: date, multa_gerada: Decimal) -> None:
        if not self.ativo:
            raise EmprestimoJaDevolvidoError(
                f"O empréstimo '{self._id_emprestimo}' já foi devolvido."
            )
        if data_devolucao < self._data_emprestimo:
            raise ErroValidacao(
                "A data de devolução não pode ser anterior à data do empréstimo."
            )
        self._data_devolucao = data_devolucao
        self._multa_gerada = _quantizar_moeda(multa_gerada)
        self._status = StatusEmprestimo.DEVOLVIDO

    def __repr__(self) -> str:
        return (
            f"Emprestimo(id={self._id_emprestimo!r}, isbn={self._isbn_livro!r}, "
            f"usuario={self._id_usuario!r}, status={str(self._status)!r})"
        )


class Reserva:
    """Representa uma entrada na fila FIFO de reservas de um livro."""

    def __init__(
        self,
        id_reserva: str,
        isbn_livro: str,
        id_usuario: str,
        data_reserva: date,
    ) -> None:
        self._id_reserva = _validar_texto_nao_vazio(id_reserva, "id_reserva")
        self._isbn_livro = _validar_texto_nao_vazio(isbn_livro, "isbn_livro")
        self._id_usuario = _validar_texto_nao_vazio(id_usuario, "id_usuario")
        self._data_reserva = data_reserva
        self._status = StatusReserva.ATIVA
        self._data_encerramento: Optional[date] = None

    @property
    def id_reserva(self) -> str:
        return self._id_reserva

    @property
    def isbn_livro(self) -> str:
        return self._isbn_livro

    @property
    def id_usuario(self) -> str:
        return self._id_usuario

    @property
    def data_reserva(self) -> date:
        return self._data_reserva

    @property
    def status(self) -> StatusReserva:
        return self._status

    @property
    def data_encerramento(self) -> Optional[date]:
        return self._data_encerramento

    @property
    def ativa(self) -> bool:
        return self._status == StatusReserva.ATIVA

    def _marcar_atendida(self, data_atendimento: date) -> None:
        if not self.ativa:
            raise ReservaJaEncerradaError(
                f"A reserva '{self._id_reserva}' já foi encerrada."
            )
        self._status = StatusReserva.ATENDIDA
        self._data_encerramento = data_atendimento

    def _marcar_cancelada(self, data_cancelamento: date) -> None:
        if not self.ativa:
            raise ReservaJaEncerradaError(
                f"A reserva '{self._id_reserva}' já foi encerrada."
            )
        self._status = StatusReserva.CANCELADA
        self._data_encerramento = data_cancelamento

    def __repr__(self) -> str:
        return (
            f"Reserva(id={self._id_reserva!r}, isbn={self._isbn_livro!r}, "
            f"usuario={self._id_usuario!r}, status={str(self._status)!r})"
        )


# =============================================================================
# Comprovantes e relatórios de consulta
# =============================================================================


@dataclass(frozen=True)
class ComprovanteDevolucao:
    """Resultado detalhado de uma devolução registrada."""

    emprestimo: Emprestimo
    dias_atraso: int
    multa_aplicada: Decimal
    multa_total_pendente_usuario: Decimal
    usuario_prioritario_reserva: Optional[str]


@dataclass(frozen=True)
class ComprovanteQuitacao:
    """Resultado detalhado de um pagamento/quitação de multas."""

    id_usuario: str
    valor_pago: Decimal
    saldo_restante: Decimal
    data_pagamento: date
    quitado_integralmente: bool


@dataclass(frozen=True)
class SituacaoMultas:
    """Resumo financeiro das multas de um usuário."""

    id_usuario: str
    nome_usuario: str
    saldo_pendente: Decimal
    bloqueado_para_emprestimo: bool
    historico: Tuple[LancamentoMulta, ...]


# =============================================================================
# Coordenador principal: Biblioteca
# =============================================================================


class Biblioteca:
    """Sistema de Gestão de Biblioteca com controle de estoque, reservas FIFO e multas."""

    def __init__(
        self,
        calculadora_multa: Optional[CalculadoraMultaProgressiva] = None,
        limite_multa_bloqueio: Union[Decimal, int, float, str] = Decimal("0.00"),
        perfis: Optional[Sequence[RegraPerfil]] = None,
    ) -> None:
        self._calculadora_multa = (
            calculadora_multa
            if calculadora_multa is not None
            else CalculadoraMultaProgressiva()
        )
        limite_bloqueio = _quantizar_moeda(
            _para_decimal(limite_multa_bloqueio, "limite_multa_bloqueio")
        )
        if limite_bloqueio < Decimal("0.00"):
            raise ErroValidacao(
                "O limite de multa para bloqueio não pode ser negativo."
            )
        self._limite_multa_bloqueio = limite_bloqueio

        self._perfis: Dict[str, RegraPerfil] = {}
        regras_padrao = (
            RegraPerfil(PerfilUsuario.ESTUDANTE.value, limite_emprestimos=3, prazo_dias=14),
            RegraPerfil(PerfilUsuario.PROFESSOR.value, limite_emprestimos=5, prazo_dias=30),
            RegraPerfil(PerfilUsuario.COMUNIDADE.value, limite_emprestimos=2, prazo_dias=7),
        )
        for regra in regras_padrao:
            self._perfis[_normalizar_texto_busca(regra.nome)] = regra
        if perfis is not None:
            for regra in perfis:
                self._perfis[_normalizar_texto_busca(regra.nome)] = regra

        self._livros: Dict[str, Livro] = {}
        self._usuarios: Dict[str, Usuario] = {}
        self._emprestimos: Dict[str, Emprestimo] = {}
        self._reservas: Dict[str, Reserva] = {}
        self._filas_reserva: Dict[str, Deque[Reserva]] = {}
        self._seq_emprestimo = 0
        self._seq_reserva = 0

    # -------------------------------------------------------------------------
    # Métodos internos auxiliares
    # -------------------------------------------------------------------------

    def _obter_livro_ou_erro(self, isbn: str) -> Livro:
        chave = _normalizar_isbn(isbn)
        livro = self._livros.get(chave)
        if livro is None:
            raise LivroNaoEncontradoError(
                f"Livro com ISBN '{isbn}' não encontrado."
            )
        return livro

    def _obter_usuario_ou_erro(self, identificador: str) -> Usuario:
        chave = _validar_texto_nao_vazio(identificador, "identificador")
        usuario = self._usuarios.get(chave)
        if usuario is None:
            raise UsuarioNaoEncontradoError(
                f"Usuário com identificador '{identificador}' não encontrado."
            )
        return usuario

    def _resolver_perfil(
        self, perfil: Union[PerfilUsuario, str]
    ) -> Tuple[Union[PerfilUsuario, str], RegraPerfil]:
        texto_perfil = (
            perfil.value if isinstance(perfil, PerfilUsuario) else perfil
        )
        if not isinstance(texto_perfil, str) or not texto_perfil.strip():
            raise PerfilInvalidoError("O perfil do usuário não pode ser vazio.")

        chave = _normalizar_texto_busca(texto_perfil)
        regra = self._perfis.get(chave)
        if regra is None:
            disponiveis = ", ".join(r.nome for r in self._perfis.values())
            raise PerfilInvalidoError(
                f"Perfil '{texto_perfil}' não cadastrado. Perfis válidos: {disponiveis}."
            )

        try:
            perfil_tipado: Union[PerfilUsuario, str] = PerfilUsuario(chave)
        except ValueError:
            perfil_tipado = regra.nome
        return perfil_tipado, regra

    def _usuario_possui_emprestimo_ativo(
        self, id_usuario: str, isbn_normalizado: str
    ) -> bool:
        for emprestimo in self._emprestimos.values():
            if (
                emprestimo.ativo
                and emprestimo.id_usuario == id_usuario
                and _normalizar_isbn(emprestimo.isbn_livro) == isbn_normalizado
            ):
                return True
        return False

    def _usuario_possui_reserva_ativa(
        self, id_usuario: str, isbn_normalizado: str
    ) -> bool:
        fila = self._filas_reserva.get(isbn_normalizado)
        if not fila:
            return False
        return any(reserva.id_usuario == id_usuario for reserva in fila)

    def _proximo_id_emprestimo(self) -> str:
        self._seq_emprestimo += 1
        return f"EMP-{self._seq_emprestimo:04d}"

    def _proximo_id_reserva(self) -> str:
        self._seq_reserva += 1
        return f"RES-{self._seq_reserva:04d}"

    # -------------------------------------------------------------------------
    # 1. Cadastro e consulta de livros, perfis e usuários
    # -------------------------------------------------------------------------

    def cadastrar_perfil(
        self, nome: str, limite_emprestimos: int, prazo_dias: int
    ) -> RegraPerfil:
        """Cadastra ou atualiza a regra de um perfil de usuário."""
        regra = RegraPerfil(
            nome=nome,
            limite_emprestimos=limite_emprestimos,
            prazo_dias=prazo_dias,
        )
        self._perfis[_normalizar_texto_busca(regra.nome)] = regra
        return regra

    def cadastrar_livro(
        self,
        isbn: str,
        titulo: str,
        autor: str,
        ano_publicacao: int,
        quantidade_exemplares: int,
    ) -> Livro:
        """Cadastra um novo livro no acervo, impedindo ISBN duplicado."""
        isbn_norm = _normalizar_isbn(isbn)
        if isbn_norm in self._livros:
            raise LivroJaCadastradoError(
                f"Já existe um livro cadastrado com o ISBN '{isbn}'."
            )
        livro = Livro(
            isbn=isbn,
            titulo=titulo,
            autor=autor,
            ano_publicacao=ano_publicacao,
            quantidade_exemplares=quantidade_exemplares,
        )
        self._livros[isbn_norm] = livro
        return livro

    def adicionar_exemplares(self, isbn: str, quantidade: int) -> Livro:
        """Adiciona novos exemplares físicos ao estoque de um livro existente."""
        livro = self._obter_livro_ou_erro(isbn)
        livro._adicionar_exemplares(quantidade)
        return livro

    def consultar_livro_por_isbn(self, isbn: str) -> Optional[Livro]:
        """Consulta um livro pelo ISBN exato (ignorando hífens e espaços)."""
        isbn_norm = _normalizar_isbn(isbn)
        return self._livros.get(isbn_norm)

    def consultar_livros_por_titulo(self, titulo: str) -> List[Livro]:
        """Consulta livros cujo título contenha o termo buscado (sem acentos/maiúsculas)."""
        termo = _normalizar_texto_busca(titulo)
        if not termo:
            raise ErroValidacao("O termo de busca por título não pode ser vazio.")
        return [
            livro
            for livro in self._livros.values()
            if termo in _normalizar_texto_busca(livro.titulo)
        ]

    def consultar_livros_por_autor(self, autor: str) -> List[Livro]:
        """Consulta livros cujo autor contenha o termo buscado (sem acentos/maiúsculas)."""
        termo = _normalizar_texto_busca(autor)
        if not termo:
            raise ErroValidacao("O termo de busca por autor não pode ser vazio.")
        return [
            livro
            for livro in self._livros.values()
            if termo in _normalizar_texto_busca(livro.autor)
        ]

    def consultar_livros(
        self,
        isbn: Optional[str] = None,
        titulo: Optional[str] = None,
        autor: Optional[str] = None,
    ) -> List[Livro]:
        """Consulta livros combinando filtros opcionais de ISBN, título e autor."""
        resultados = list(self._livros.values())
        if isbn is not None:
            isbn_norm = _normalizar_isbn(isbn)
            resultados = [
                livro for livro in resultados if livro.isbn_normalizado == isbn_norm
            ]
        if titulo is not None:
            termo_titulo = _normalizar_texto_busca(titulo)
            if not termo_titulo:
                raise ErroValidacao("O filtro de título não pode ser vazio.")
            resultados = [
                livro
                for livro in resultados
                if termo_titulo in _normalizar_texto_busca(livro.titulo)
            ]
        if autor is not None:
            termo_autor = _normalizar_texto_busca(autor)
            if not termo_autor:
                raise ErroValidacao("O filtro de autor não pode ser vazio.")
            resultados = [
                livro
                for livro in resultados
                if termo_autor in _normalizar_texto_busca(livro.autor)
            ]
        return resultados

    def listar_livros(self) -> List[Livro]:
        """Retorna todos os livros cadastrados no acervo."""
        return list(self._livros.values())

    def cadastrar_usuario(
        self,
        identificador: str,
        nome: str,
        perfil: Union[PerfilUsuario, str],
    ) -> Usuario:
        """Cadastra um usuário associando-o ao limite e prazo do seu perfil."""
        id_limpo = _validar_texto_nao_vazio(identificador, "identificador")
        if id_limpo in self._usuarios:
            raise UsuarioJaCadastradoError(
                f"Já existe um usuário cadastrado com o identificador '{id_limpo}'."
            )
        perfil_resolvido, regra = self._resolver_perfil(perfil)
        usuario = Usuario(
            identificador=id_limpo,
            nome=nome,
            perfil=perfil_resolvido,
            regra_perfil=regra,
        )
        self._usuarios[id_limpo] = usuario
        return usuario

    def consultar_usuario(self, identificador: str) -> Optional[Usuario]:
        """Retorna o usuário correspondente ao identificador, ou None se inexistente."""
        id_limpo = _validar_texto_nao_vazio(identificador, "identificador")
        return self._usuarios.get(id_limpo)

    def listar_usuarios(self) -> List[Usuario]:
        """Retorna todos os usuários cadastrados."""
        return list(self._usuarios.values())

    # -------------------------------------------------------------------------
    # 2. Controle de empréstimo e devolução
    # -------------------------------------------------------------------------

    def emprestar_livro(
        self,
        id_usuario: str,
        isbn: str,
        data_emprestimo: Optional[date] = None,
    ) -> Emprestimo:
        """Registra um empréstimo após validar usuário, livro, limites, multas e fila."""
        data_emp = _normalizar_data(data_emprestimo)
        usuario = self._obter_usuario_ou_erro(id_usuario)
        livro = self._obter_livro_ou_erro(isbn)

        if usuario.multas_pendentes > self._limite_multa_bloqueio:
            raise MultaPendenteError(
                f"Usuário '{usuario.identificador}' possui R$ {usuario.multas_pendentes} "
                f"em multas pendentes e está bloqueado para novos empréstimos."
            )

        emprestimos_ativos = self.listar_emprestimos_ativos(
            id_usuario=usuario.identificador
        )
        if len(emprestimos_ativos) >= usuario.limite_emprestimos:
            raise LimiteEmprestimosExcedidoError(
                f"Usuário '{usuario.identificador}' atingiu o limite de "
                f"{usuario.limite_emprestimos} empréstimo(s) simultâneo(s) do perfil "
                f"'{usuario.perfil}'."
            )

        if not livro.possui_exemplares_disponiveis:
            raise LivroIndisponivelError(
                f"Não há exemplares disponíveis para o livro '{livro.titulo}'."
            )

        fila = self._filas_reserva.get(livro.isbn_normalizado)
        reserva_atendida: Optional[Reserva] = None
        if fila:
            primeiro_da_fila = fila[0]
            if primeiro_da_fila.id_usuario == usuario.identificador:
                reserva_atendida = primeiro_da_fila
            elif any(r.id_usuario == usuario.identificador for r in fila):
                raise PrioridadeReservaError(
                    f"O livro '{livro.titulo}' possui fila de reserva ativa; apenas o "
                    f"primeiro usuário da fila ('{primeiro_da_fila.id_usuario}') "
                    f"tem prioridade para efetuar o empréstimo."
                )
            elif livro.exemplares_disponiveis <= len(fila):
                raise PrioridadeReservaError(
                    f"Os exemplares disponíveis de '{livro.titulo}' estão reservados. "
                    f"Prioridade atual pertence ao usuário '{primeiro_da_fila.id_usuario}'."
                )

        if reserva_atendida is not None and fila is not None:
            fila.popleft()
            reserva_atendida._marcar_atendida(data_emp)
            if not fila:
                del self._filas_reserva[livro.isbn_normalizado]

        livro._decrementar_disponiveis()
        data_prevista = data_emp + timedelta(days=usuario.prazo_emprestimo_dias)
        emprestimo = Emprestimo(
            id_emprestimo=self._proximo_id_emprestimo(),
            isbn_livro=livro.isbn,
            id_usuario=usuario.identificador,
            data_emprestimo=data_emp,
            data_prevista_devolucao=data_prevista,
        )
        self._emprestimos[emprestimo.id_emprestimo] = emprestimo
        return emprestimo

    def devolver_livro(
        self,
        id_emprestimo: str,
        data_devolucao: Optional[date] = None,
    ) -> ComprovanteDevolucao:
        """Registra a devolução, atualiza estoque disponível e aplica multa se houver atraso."""
        id_limpo = _validar_texto_nao_vazio(id_emprestimo, "id_emprestimo")
        emprestimo = self._emprestimos.get(id_limpo)
        if emprestimo is None:
            raise EmprestimoNaoEncontradoError(
                f"Empréstimo '{id_emprestimo}' não encontrado."
            )
        if not emprestimo.ativo:
            raise EmprestimoJaDevolvidoError(
                f"O empréstimo '{id_emprestimo}' já foi encerrado."
            )

        data_dev = _normalizar_data(data_devolucao)
        if data_dev < emprestimo.data_emprestimo:
            raise ErroValidacao(
                "A data de devolução não pode ser anterior à data do empréstimo."
            )

        livro = self._obter_livro_ou_erro(emprestimo.isbn_livro)
        usuario = self._obter_usuario_ou_erro(emprestimo.id_usuario)

        dias_atraso = max(0, (data_dev - emprestimo.data_prevista_devolucao).days)
        multa = self._calculadora_multa.calcular(dias_atraso)

        emprestimo._encerrar(data_devolucao=data_dev, multa_gerada=multa)
        livro._incrementar_disponiveis()

        if multa > Decimal("0.00"):
            usuario._registrar_multa(
                valor=multa,
                data=data_dev,
                descricao=(
                    f"Atraso de {dias_atraso} dia(s) na devolução do empréstimo "
                    f"{emprestimo.id_emprestimo} (ISBN {livro.isbn})."
                ),
            )

        proxima_reserva = self.obter_proximo_reservante(livro.isbn)
        return ComprovanteDevolucao(
            emprestimo=emprestimo,
            dias_atraso=dias_atraso,
            multa_aplicada=multa,
            multa_total_pendente_usuario=usuario.multas_pendentes,
            usuario_prioritario_reserva=(
                proxima_reserva.id_usuario if proxima_reserva is not None else None
            ),
        )

    def devolver_livro_por_usuario(
        self,
        id_usuario: str,
        isbn: str,
        data_devolucao: Optional[date] = None,
    ) -> ComprovanteDevolucao:
        """Localiza o empréstimo ativo mais antigo do usuário para o ISBN e o devolve."""
        usuario = self._obter_usuario_ou_erro(id_usuario)
        livro = self._obter_livro_ou_erro(isbn)
        ativos = self.listar_emprestimos_ativos(
            id_usuario=usuario.identificador, isbn=livro.isbn
        )
        if not ativos:
            raise EmprestimoNaoEncontradoError(
                f"Não há empréstimo ativo do livro '{livro.isbn}' para o usuário "
                f"'{usuario.identificador}'."
            )
        return self.devolver_livro(
            ativos[0].id_emprestimo, data_devolucao=data_devolucao
        )

    def listar_emprestimos_ativos(
        self,
        id_usuario: Optional[str] = None,
        isbn: Optional[str] = None,
    ) -> List[Emprestimo]:
        """Lista empréstimos atualmente ativos, com filtros opcionais."""
        isbn_norm = _normalizar_isbn(isbn) if isbn is not None else None
        id_user = (
            _validar_texto_nao_vazio(id_usuario, "id_usuario")
            if id_usuario is not None
            else None
        )
        return [
            emp
            for emp in self._emprestimos.values()
            if emp.ativo
            and (id_user is None or emp.id_usuario == id_user)
            and (isbn_norm is None or _normalizar_isbn(emp.isbn_livro) == isbn_norm)
        ]

    def listar_historico_emprestimos(
        self,
        id_usuario: Optional[str] = None,
        isbn: Optional[str] = None,
    ) -> List[Emprestimo]:
        """Lista todos os empréstimos (ativos e devolvidos), com filtros opcionais."""
        isbn_norm = _normalizar_isbn(isbn) if isbn is not None else None
        id_user = (
            _validar_texto_nao_vazio(id_usuario, "id_usuario")
            if id_usuario is not None
            else None
        )
        return [
            emp
            for emp in self._emprestimos.values()
            if (id_user is None or emp.id_usuario == id_user)
            and (isbn_norm is None or _normalizar_isbn(emp.isbn_livro) == isbn_norm)
        ]

    # -------------------------------------------------------------------------
    # 3. Fila de reserva (FIFO)
    # -------------------------------------------------------------------------

    def reservar_livro(
        self,
        id_usuario: str,
        isbn: str,
        data_reserva: Optional[date] = None,
    ) -> Reserva:
        """Insere usuário na fila FIFO de reserva quando não há exemplares livres."""
        data_res = _normalizar_data(data_reserva)
        usuario = self._obter_usuario_ou_erro(id_usuario)
        livro = self._obter_livro_ou_erro(isbn)

        if self._usuario_possui_emprestimo_ativo(
            usuario.identificador, livro.isbn_normalizado
        ):
            raise LivroJaEmprestadoAoUsuarioError(
                f"Usuário '{usuario.identificador}' não pode reservar o livro "
                f"'{livro.titulo}' porque já o possui emprestado."
            )

        if self._usuario_possui_reserva_ativa(
            usuario.identificador, livro.isbn_normalizado
        ):
            raise ReservaDuplicadaError(
                f"Usuário '{usuario.identificador}' já possui uma reserva ativa "
                f"para o livro '{livro.titulo}'."
            )

        fila = self._filas_reserva.get(livro.isbn_normalizado)
        reservas_ativas = len(fila) if fila is not None else 0
        if livro.exemplares_disponiveis > reservas_ativas:
            raise LivroDisponivelParaEmprestimoError(
                f"O livro '{livro.titulo}' possui exemplar disponível sem reserva "
                f"pendente; realize o empréstimo diretamente."
            )

        reserva = Reserva(
            id_reserva=self._proximo_id_reserva(),
            isbn_livro=livro.isbn,
            id_usuario=usuario.identificador,
            data_reserva=data_res,
        )
        self._reservas[reserva.id_reserva] = reserva
        if fila is None:
            fila = deque()
            self._filas_reserva[livro.isbn_normalizado] = fila
        fila.append(reserva)
        return reserva

    def cancelar_reserva(
        self,
        id_reserva: str,
        data_cancelamento: Optional[date] = None,
    ) -> Reserva:
        """Cancela uma reserva ativa pelo identificador e libera a próxima posição."""
        id_limpo = _validar_texto_nao_vazio(id_reserva, "id_reserva")
        reserva = self._reservas.get(id_limpo)
        if reserva is None:
            raise ReservaNaoEncontradaError(
                f"Reserva '{id_reserva}' não encontrada."
            )
        if not reserva.ativa:
            raise ReservaJaEncerradaError(
                f"A reserva '{id_reserva}' já está encerrada."
            )

        data_canc = _normalizar_data(data_cancelamento)
        isbn_norm = _normalizar_isbn(reserva.isbn_livro)
        fila = self._filas_reserva.get(isbn_norm)
        if fila is not None:
            fila.remove(reserva)
            if not fila:
                del self._filas_reserva[isbn_norm]

        reserva._marcar_cancelada(data_canc)
        return reserva

    def cancelar_reserva_por_usuario(
        self,
        id_usuario: str,
        isbn: str,
        data_cancelamento: Optional[date] = None,
    ) -> Reserva:
        """Cancela a reserva ativa de um usuário específico para determinado ISBN."""
        usuario = self._obter_usuario_ou_erro(id_usuario)
        livro = self._obter_livro_ou_erro(isbn)
        fila = self._filas_reserva.get(livro.isbn_normalizado)
        if fila:
            for reserva in fila:
                if reserva.id_usuario == usuario.identificador:
                    return self.cancelar_reserva(
                        reserva.id_reserva, data_cancelamento=data_cancelamento
                    )
        raise ReservaNaoEncontradaError(
            f"Não há reserva ativa do usuário '{usuario.identificador}' "
            f"para o livro '{livro.isbn}'."
        )

    def consultar_fila_reservas(self, isbn: str) -> List[Reserva]:
        """Retorna a fila de reservas ativas para o livro em ordem FIFO."""
        livro = self._obter_livro_ou_erro(isbn)
        fila = self._filas_reserva.get(livro.isbn_normalizado)
        return list(fila) if fila is not None else []

    def obter_proximo_reservante(self, isbn: str) -> Optional[Reserva]:
        """Retorna a primeira reserva ativa da fila (quem tem prioridade), se houver."""
        livro = self._obter_livro_ou_erro(isbn)
        fila = self._filas_reserva.get(livro.isbn_normalizado)
        return fila[0] if fila else None

    def obter_posicao_reserva(self, id_usuario: str, isbn: str) -> Optional[int]:
        """Retorna a posição (base 1) do usuário na fila de reserva, ou None."""
        usuario = self._obter_usuario_ou_erro(id_usuario)
        livro = self._obter_livro_ou_erro(isbn)
        fila = self._filas_reserva.get(livro.isbn_normalizado)
        if not fila:
            return None
        for indice, reserva in enumerate(fila, start=1):
            if reserva.id_usuario == usuario.identificador:
                return indice
        return None

    # -------------------------------------------------------------------------
    # 4. Consulta, cálculo e quitação de multas
    # -------------------------------------------------------------------------

    def calcular_multa(self, dias_atraso: int) -> Decimal:
        """Simula o valor da multa progressiva para a quantidade de dias informada."""
        return self._calculadora_multa.calcular(dias_atraso)

    def consultar_multas_pendentes(self, id_usuario: str) -> Decimal:
        """Retorna o saldo atual de multas pendentes do usuário."""
        usuario = self._obter_usuario_ou_erro(id_usuario)
        return usuario.multas_pendentes

    def consultar_situacao_multas(self, id_usuario: str) -> SituacaoMultas:
        """Retorna a situação completa de multas e o histórico do usuário."""
        usuario = self._obter_usuario_ou_erro(id_usuario)
        return SituacaoMultas(
            id_usuario=usuario.identificador,
            nome_usuario=usuario.nome,
            saldo_pendente=usuario.multas_pendentes,
            bloqueado_para_emprestimo=(
                usuario.multas_pendentes > self._limite_multa_bloqueio
            ),
            historico=usuario.historico_multas,
        )

    def quitar_multas(
        self,
        id_usuario: str,
        valor: Optional[Union[Decimal, int, float, str]] = None,
        data_pagamento: Optional[date] = None,
    ) -> ComprovanteQuitacao:
        """Registra pagamento parcial ou integral das multas pendentes do usuário."""
        usuario = self._obter_usuario_ou_erro(id_usuario)
        if usuario.multas_pendentes <= Decimal("0.00"):
            raise SemMultasPendentesError(
                f"O usuário '{usuario.identificador}' não possui multas pendentes."
            )

        data_pag = _normalizar_data(data_pagamento)
        valor_pagamento = (
            usuario.multas_pendentes
            if valor is None
            else _quantizar_moeda(_para_decimal(valor, "valor"))
        )

        saldo_restante = usuario._registrar_pagamento(
            valor=valor_pagamento,
            data=data_pag,
            descricao=(
                "Quitação integral de multas pendentes."
                if valor is None or valor_pagamento == usuario.multas_pendentes
                else "Pagamento parcial de multas pendentes."
            ),
        )
        return ComprovanteQuitacao(
            id_usuario=usuario.identificador,
            valor_pago=valor_pagamento,
            saldo_restante=saldo_restante,
            data_pagamento=data_pag,
            quitado_integralmente=(saldo_restante == Decimal("0.00")),
        )


# =============================================================================
# Demonstração e verificação funcional dos requisitos
# =============================================================================


if __name__ == "__main__":
    biblioteca = Biblioteca()

    # 1. Cadastro de livros e consultas
    livro_casmurro = biblioteca.cadastrar_livro(
        "978-85-359-0277-8", "Dom Casmurro", "Machado de Assis", 1899, 1
    )
    livro_python = biblioteca.cadastrar_livro(
        "978-0-13-468599-1", "Effective Python", "Brett Slatkin", 2019, 2
    )
    livro_clean = biblioteca.cadastrar_livro(
        "978-0-13-235088-4", "Clean Code", "Robert C. Martin", 2008, 1
    )
    livro_refactoring = biblioteca.cadastrar_livro(
        "978-0-13-475759-9", "Refactoring", "Martin Fowler", 2018, 1
    )

    assert biblioteca.consultar_livro_por_isbn("9788535902778") is livro_casmurro
    assert len(biblioteca.consultar_livros_por_titulo("casmurro")) == 1
    assert len(biblioteca.consultar_livros_por_autor("machado")) == 1

    # Cadastro de usuários com perfis distintos
    estudante = biblioteca.cadastrar_usuario(
        "EST01", "Ana Silva", PerfilUsuario.ESTUDANTE
    )
    professor = biblioteca.cadastrar_usuario("PROF01", "Carlos Souza", "professor")
    comunidade = biblioteca.cadastrar_usuario(
        "COM01", "Beatriz Lima", PerfilUsuario.COMUNIDADE
    )

    assert estudante.limite_emprestimos == 3 and estudante.prazo_emprestimo_dias == 14
    assert professor.limite_emprestimos == 5 and professor.prazo_emprestimo_dias == 30
    assert comunidade.limite_emprestimos == 2 and comunidade.prazo_emprestimo_dias == 7

    # 2. Controle de empréstimo e limite por perfil
    emp_com1 = biblioteca.emprestar_livro(
        "COM01", livro_python.isbn, data_emprestimo=date(2026, 1, 1)
    )
    emp_com2 = biblioteca.emprestar_livro(
        "COM01", livro_clean.isbn, data_emprestimo=date(2026, 1, 1)
    )
    assert emp_com1.data_prevista_devolucao == date(2026, 1, 8)

    try:
        biblioteca.emprestar_livro(
            "COM01", livro_refactoring.isbn, data_emprestimo=date(2026, 1, 2)
        )
        raise AssertionError("Deveria bloquear acima do limite do perfil comunidade.")
    except LimiteEmprestimosExcedidoError:
        pass

    # Devolução no prazo libera limite do usuário comunidade
    biblioteca.devolver_livro(emp_com1.id_emprestimo, data_devolucao=date(2026, 1, 5))
    assert livro_python.exemplares_disponiveis == 2

    # 3. Fila de reserva (FIFO), bloqueios e prioridade na devolução
    emp_est = biblioteca.emprestar_livro(
        "EST01", livro_casmurro.isbn, data_emprestimo=date(2026, 1, 1)
    )
    assert livro_casmurro.exemplares_disponiveis == 0

    try:
        biblioteca.reservar_livro("EST01", livro_casmurro.isbn)
        raise AssertionError("Usuário com livro emprestado não pode reservá-lo.")
    except LivroJaEmprestadoAoUsuarioError:
        pass

    res_prof = biblioteca.reservar_livro(
        "PROF01", livro_casmurro.isbn, data_reserva=date(2026, 1, 2)
    )
    res_com = biblioteca.reservar_livro(
        "COM01", livro_casmurro.isbn, data_reserva=date(2026, 1, 3)
    )

    try:
        biblioteca.reservar_livro("PROF01", livro_casmurro.isbn)
        raise AssertionError("Não deve permitir reserva duplicada do mesmo usuário.")
    except ReservaDuplicadaError:
        pass

    # 4. Devolução com 12 dias de atraso e cálculo progressivo de multa
    # Faixas padrão: 3*1.00 + 7*2.50 + 2*5.00 = 3.00 + 17.50 + 10.00 = R$ 30.50
    comp_dev = biblioteca.devolver_livro(
        emp_est.id_emprestimo, data_devolucao=date(2026, 1, 27)
    )
    assert comp_dev.dias_atraso == 12
    assert comp_dev.multa_aplicada == Decimal("30.50")
    assert comp_dev.usuario_prioritario_reserva == "PROF01"
    assert livro_casmurro.exemplares_disponiveis == 1
    assert biblioteca.calcular_multa(50) == Decimal("100.00")  # Teto máximo

    # Bloqueio de novo empréstimo por multa pendente
    try:
        biblioteca.emprestar_livro(
            "EST01", livro_refactoring.isbn, data_emprestimo=date(2026, 1, 28)
        )
        raise AssertionError("Multa pendente deve bloquear novos empréstimos.")
    except MultaPendenteError:
        pass

    # Consulta e quitação parcial + integral de multas
    assert biblioteca.consultar_multas_pendentes("EST01") == Decimal("30.50")
    pag_parcial = biblioteca.quitar_multas(
        "EST01", valor="10.50", data_pagamento=date(2026, 1, 28)
    )
    assert pag_parcial.saldo_restante == Decimal("20.00")
    assert not pag_parcial.quitado_integralmente

    pag_final = biblioteca.quitar_multas("EST01", data_pagamento=date(2026, 1, 28))
    assert pag_final.saldo_restante == Decimal("0.00")
    assert pag_final.quitado_integralmente

    # Prioridade na fila: apenas PROF01 pode retirar; nem EST01 nem COM01 podem furar fila
    for usuario_sem_vez in ("EST01", "COM01"):
        try:
            biblioteca.emprestar_livro(
                usuario_sem_vez, livro_casmurro.isbn, data_emprestimo=date(2026, 1, 28)
            )
            raise AssertionError("Apenas o primeiro da fila deve ter prioridade.")
        except PrioridadeReservaError:
            pass

    # Cancelamento da primeira reserva passa a prioridade para COM01
    biblioteca.cancelar_reserva(res_prof.id_reserva, data_cancelamento=date(2026, 1, 28))
    assert biblioteca.obter_posicao_reserva("COM01", livro_casmurro.isbn) == 1

    emp_com_reserva = biblioteca.emprestar_livro(
        "COM01", livro_casmurro.isbn, data_emprestimo=date(2026, 1, 28)
    )
    assert res_com.status == StatusReserva.ATENDIDA
    assert emp_com_reserva.data_prevista_devolucao == date(2026, 2, 4)
    assert livro_casmurro.exemplares_disponiveis == 0

    print("Todas as verificações do Sistema de Gestão de Biblioteca foram aprovadas.")
